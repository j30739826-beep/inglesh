import os
import sqlite3
from datetime import datetime, timedelta
from functools import wraps
from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    send_from_directory,
    jsonify,
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = "clave-secreta-ingles1-unefa-dev"

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DB_PATH = os.path.join(BASE_DIR, "ingles1.db")
UPLOAD_FOLDER = os.path.join(BASE_DIR, "static", "uploads")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def formatear_duracion(segundos):
    segundos = max(0, int(segundos or 0))
    mins = segundos // 60
    segs = segundos % 60
    return f"{mins:02d}:{segs:02d}"


def sincronizar_cronograma_unidades(conn):
    """Avanza automáticamente de unidad cuando vence su duración en días."""
    unidades = conn.execute("SELECT * FROM unidades ORDER BY numero ASC, id ASC").fetchall()
    if not unidades:
        return

    ahora = datetime.now()
    unidades_list = [dict(u) for u in unidades]

    # Asegurar que al menos haya una unidad activa si ninguna está habilitada y no se han completado todas
    algun_activa = any(u["estado"] == "activa" for u in unidades_list)
    if not algun_activa:
        pendientes = [u for u in unidades_list if u["estado"] != "completada"]
        if pendientes:
            primera = pendientes[0]
            duracion = max(1, int(primera.get("duracion_dias") or 7))
            inicio_str = ahora.strftime("%Y-%m-%d %H:%M:%S")
            fin_str = (ahora + timedelta(days=duracion)).strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                "UPDATE unidades SET estado = 'activa', fecha_inicio = ?, fecha_fin = ? WHERE id = ?",
                (inicio_str, fin_str, primera["id"]),
            )
            primera["estado"] = "activa"
            primera["fecha_inicio"] = inicio_str
            primera["fecha_fin"] = fin_str

    for idx, u in enumerate(unidades_list):
        if u["estado"] == "activa" and u.get("fecha_fin"):
            try:
                fin_dt = datetime.strptime(u["fecha_fin"], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue

            if ahora >= fin_dt:
                conn.execute(
                    "UPDATE unidades SET estado = 'completada' WHERE id = ?",
                    (u["id"],),
                )
                u["estado"] = "completada"

                if idx + 1 < len(unidades_list):
                    siguiente = unidades_list[idx + 1]
                    dur_sig = max(1, int(siguiente.get("duracion_dias") or 7))
                    nuevo_inicio = ahora.strftime("%Y-%m-%d %H:%M:%S")
                    nuevo_fin = (ahora + timedelta(days=dur_sig)).strftime("%Y-%m-%d %H:%M:%S")
                    conn.execute(
                        "UPDATE unidades SET estado = 'activa', fecha_inicio = ?, fecha_fin = ? WHERE id = ?",
                        (nuevo_inicio, nuevo_fin, siguiente["id"]),
                    )
                    siguiente["estado"] = "activa"
                    siguiente["fecha_inicio"] = nuevo_inicio
                    siguiente["fecha_fin"] = nuevo_fin

    conn.commit()


def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            nombre TEXT NOT NULL,
            rol TEXT NOT NULL CHECK (rol IN ('admin', 'estudiante'))
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS unidades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            numero INTEGER NOT NULL,
            titulo TEXT NOT NULL,
            descripcion TEXT,
            duracion_dias INTEGER NOT NULL DEFAULT 7,
            fecha_inicio TEXT,
            fecha_fin TEXT,
            estado TEXT NOT NULL DEFAULT 'bloqueada'
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS materiales (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unidad_id INTEGER NOT NULL,
            titulo TEXT NOT NULL,
            tipo TEXT NOT NULL,
            archivo TEXT,
            enlace TEXT,
            FOREIGN KEY (unidad_id) REFERENCES unidades(id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS examenes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unidad_id INTEGER NOT NULL,
            titulo TEXT NOT NULL,
            duracion_min INTEGER NOT NULL DEFAULT 15,
            activo INTEGER NOT NULL DEFAULT 1,
            FOREIGN KEY (unidad_id) REFERENCES unidades(id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS preguntas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            examen_id INTEGER NOT NULL,
            tipo TEXT NOT NULL CHECK (tipo IN ('seleccion', 'completacion')),
            enunciado TEXT NOT NULL,
            opciones TEXT,
            respuesta_correcta TEXT NOT NULL,
            FOREIGN KEY (examen_id) REFERENCES examenes(id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS resultados_examen (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            examen_id INTEGER NOT NULL,
            estudiante_id INTEGER NOT NULL,
            puntaje REAL NOT NULL,
            tiempo_segundos INTEGER NOT NULL DEFAULT 0,
            salidas_pestana INTEGER NOT NULL DEFAULT 0,
            eventos_copiar_pegar INTEGER NOT NULL DEFAULT 0,
            sospecha_ia INTEGER NOT NULL DEFAULT 0,
            motivo_alerta TEXT,
            fecha_envio TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (examen_id) REFERENCES examenes(id),
            FOREIGN KEY (estudiante_id) REFERENCES usuarios(id)
        )
    """)

    cur.execute("SELECT COUNT(*) AS total FROM usuarios")
    if cur.fetchone()["total"] == 0:
        usuarios_iniciales = [
            ("admin", generate_password_hash("admin123"), "Docente Inglés 1 (IDM-24113)", "admin"),
            ("estudiante1", generate_password_hash("est123"), "Estudiante Inglés 1", "estudiante"),
        ]
        cur.executemany(
            "INSERT INTO usuarios (usuario, password_hash, nombre, rol) VALUES (?, ?, ?, ?)",
            usuarios_iniciales,
        )

    cur.execute("SELECT COUNT(*) AS total FROM unidades")
    if cur.fetchone()["total"] == 0:
        ahora = datetime.now()
        fin_u1 = (ahora + timedelta(days=14)).strftime("%Y-%m-%d %H:%M:%S")
        inicio_str = ahora.strftime("%Y-%m-%d %H:%M:%S")

        unidades_programa = [
            (
                1,
                "Nociones básicas y tiempos verbales",
                "1.1 Nociones básicas: descripción de sí mismo, personas, animales y cosas; pronombres sujeto, objeto y reflexivos; verbos de acción; verbo to be; números; adjetivos demostrativos, posesivos y calificativos; artículos; hora, días, meses, clima, estaciones; there is/was, there are/were; preposiciones. 1.2 Tiempos verbales: presente y pasado continuo, presente y pasado simple (adverbios de frecuencia), futuro simple y going to, presente y pasado perfecto.",
                14,
                inicio_str,
                fin_u1,
                "activa",
            ),
            (
                2,
                "Modales auxiliares y expresiones similares",
                "2.1 Capacidad y habilidad (can - could). 2.2 Posibilidad (may - might). 2.3 Sugerencia o recomendación (shall - should, ought to). 2.4 Obligación o necesidad (must, have to). 2.5 Promesa o acuerdo (will - would).",
                14,
                None,
                None,
                "bloqueada",
            ),
            (
                3,
                "Gerundios e infinitivos",
                "3.1 Gerundios e infinitivos como sujetos y objetos; verbos seguidos de gerundio o infinitivo; adjetivos seguidos de preposición y gerundio. 3.2 Comprensión lectora y desarrollo de la escritura utilizando gerundios e infinitivos como objeto y manejo de vocabulario.",
                14,
                None,
                None,
                "bloqueada",
            ),
            (
                4,
                "Estilo indirecto y voz pasiva",
                "4.1 Estilo indirecto o reportado: transformación de habla directa a indirecta, comprensión lectora y escritura, lecturas técnicas y científicas. 4.2 Voz pasiva: transformación de voz activa a pasiva, comprensión lectora y escritura, lecturas técnicas y científicas y manejo de vocabulario.",
                14,
                None,
                None,
                "bloqueada",
            ),
        ]
        cur.executemany(
            """
            INSERT INTO unidades
                (numero, titulo, descripcion, duracion_dias, fecha_inicio, fecha_fin, estado)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            unidades_programa,
        )

    conn.commit()
    conn.close()


def login_required(rol=None):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if "usuario_id" not in session:
                flash("Debes iniciar sesión primero.", "warning")
                return redirect(url_for("login"))
            if rol and session.get("rol") != rol:
                flash("No tienes permiso para acceder a esta sección.", "error")
                return redirect(url_for("login"))
            return fn(*args, **kwargs)
        return wrapper
    return decorator


@app.route("/", methods=["GET", "POST"])
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        usuario = request.form.get("usuario", "").strip()
        password = request.form.get("password", "")

        conn = get_db()
        user = conn.execute("SELECT * FROM usuarios WHERE usuario = ?", (usuario,)).fetchone()
        conn.close()

        if user and check_password_hash(user["password_hash"], password):
            session["usuario_id"] = user["id"]
            session["usuario"] = user["usuario"]
            session["nombre"] = user["nombre"]
            session["rol"] = user["rol"]
            flash(f"Bienvenido/a, {user['nombre']}.", "success")
            if user["rol"] == "admin":
                return redirect(url_for("panel_admin"))
            return redirect(url_for("panel_estudiante"))

        flash("Usuario o contraseña incorrectos.", "error")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("Sesión cerrada.", "info")
    return redirect(url_for("login"))


@app.route("/admin")
@login_required(rol="admin")
def panel_admin():
    tab = request.args.get("tab", "unidades")
    conn = get_db()
    sincronizar_cronograma_unidades(conn)

    unidades = conn.execute("SELECT * FROM unidades ORDER BY numero ASC, id ASC").fetchall()
    materiales = conn.execute("""
        SELECT m.*, u.numero AS unidad_num, u.titulo AS unidad_titulo
        FROM materiales m
        JOIN unidades u ON m.unidad_id = u.id
        ORDER BY u.numero ASC, m.id DESC
    """).fetchall()
    examenes = conn.execute("""
        SELECT e.*, u.numero AS unidad_num, u.titulo AS unidad_titulo,
               (SELECT COUNT(*) FROM preguntas p WHERE p.examen_id = e.id) AS total_preguntas
        FROM examenes e
        JOIN unidades u ON e.unidad_id = u.id
        ORDER BY e.id DESC
    """).fetchall()
    resultados_rows = conn.execute("""
        SELECT r.*, e.titulo AS examen_titulo, u.nombre AS estudiante_nombre
        FROM resultados_examen r
        JOIN examenes e ON r.examen_id = e.id
        JOIN usuarios u ON r.estudiante_id = u.id
        ORDER BY r.fecha_envio DESC
    """).fetchall()
    conn.close()

    resultados = []
    for r in resultados_rows:
        item = dict(r)
        item["tiempo_formateado"] = formatear_duracion(r["tiempo_segundos"])
        resultados.append(item)

    return render_template(
        "admin.html",
        tab=tab,
        nombre=session.get("nombre"),
        unidades=unidades,
        materiales=materiales,
        examenes=examenes,
        resultados=resultados,
    )


@app.route("/admin/crear_unidad", methods=["POST"])
@login_required(rol="admin")
def crear_unidad():
    numero = int(request.form.get("numero", 1))
    titulo = request.form.get("titulo", "").strip()
    descripcion = request.form.get("descripcion", "").strip()
    duracion_dias = max(1, int(request.form.get("duracion_dias", 14)))
    activar_ahora = bool(request.form.get("activar_ahora"))

    if not titulo:
        flash("El título de la unidad es obligatorio.", "error")
        return redirect(url_for("panel_admin", tab="unidades"))

    ahora = datetime.now()
    estado = "activa" if activar_ahora else "bloqueada"
    fecha_inicio = ahora.strftime("%Y-%m-%d %H:%M:%S") if activar_ahora else None
    fecha_fin = (ahora + timedelta(days=duracion_dias)).strftime("%Y-%m-%d %H:%M:%S") if activar_ahora else None

    conn = get_db()
    conn.execute(
        """
        INSERT INTO unidades (numero, titulo, descripcion, duracion_dias, fecha_inicio, fecha_fin, estado)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (numero, titulo, descripcion, duracion_dias, fecha_inicio, fecha_fin, estado),
    )
    conn.commit()
    conn.close()
    flash("Unidad creada en la planificación académica.", "success")
    return redirect(url_for("panel_admin", tab="unidades"))


@app.route("/admin/editar_unidad/<int:id>", methods=["POST"])
@login_required(rol="admin")
def editar_unidad(id):
    numero = max(1, int(request.form.get("numero", 1)))
    titulo = request.form.get("titulo", "").strip()
    descripcion = request.form.get("descripcion", "").strip()
    duracion_dias = max(1, int(request.form.get("duracion_dias", 14)))

    if not titulo:
        flash("El título no puede quedar vacío.", "error")
        return redirect(url_for("panel_admin", tab="unidades"))

    conn = get_db()
    unidad = conn.execute("SELECT * FROM unidades WHERE id = ?", (id,)).fetchone()
    if unidad:
        nueva_fecha_fin = unidad["fecha_fin"]
        if unidad["estado"] == "activa":
            base_inicio = unidad["fecha_inicio"]
            try:
                inicio_dt = datetime.strptime(base_inicio, "%Y-%m-%d %H:%M:%S") if base_inicio else datetime.now()
            except ValueError:
                inicio_dt = datetime.now()
            nueva_fecha_fin = (inicio_dt + timedelta(days=duracion_dias)).strftime("%Y-%m-%d %H:%M:%S")

        conn.execute(
            """
            UPDATE unidades
            SET numero = ?, titulo = ?, descripcion = ?, duracion_dias = ?, fecha_fin = ?
            WHERE id = ?
            """,
            (numero, titulo, descripcion, duracion_dias, nueva_fecha_fin, id),
        )
        conn.commit()
        flash(f"Unidad {numero} actualizada (duración: {duracion_dias} días).", "success")
    conn.close()
    return redirect(url_for("panel_admin", tab="unidades"))


@app.route("/admin/estado_unidad/<int:id>/<accion>", methods=["POST"])
@login_required(rol="admin")
def cambiar_estado_unidad(id, accion):
    conn = get_db()
    unidad = conn.execute("SELECT * FROM unidades WHERE id = ?", (id,)).fetchone()
    if not unidad:
        conn.close()
        return redirect(url_for("panel_admin", tab="unidades"))

    ahora = datetime.now()
    duracion = max(1, int(unidad["duracion_dias"] or 14))

    if accion == "activar":
        inicio_str = ahora.strftime("%Y-%m-%d %H:%M:%S")
        fin_str = (ahora + timedelta(days=duracion)).strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "UPDATE unidades SET estado = 'activa', fecha_inicio = ?, fecha_fin = ? WHERE id = ?",
            (inicio_str, fin_str, id),
        )
        flash(f"Unidad {unidad['numero']} habilitada por {duracion} días.", "success")
    elif accion == "bloquear":
        conn.execute(
            "UPDATE unidades SET estado = 'bloqueada' WHERE id = ?",
            (id,),
        )
        flash(f"Unidad {unidad['numero']} bloqueada.", "info")
    elif accion == "avanzar":
        conn.execute(
            "UPDATE unidades SET estado = 'completada' WHERE id = ?",
            (id,),
        )
        siguiente = conn.execute(
            "SELECT * FROM unidades WHERE numero > ? ORDER BY numero ASC, id ASC LIMIT 1",
            (unidad["numero"],),
        ).fetchone()
        if siguiente:
            dur_sig = max(1, int(siguiente["duracion_dias"] or 14))
            inicio_sig = ahora.strftime("%Y-%m-%d %H:%M:%S")
            fin_sig = (ahora + timedelta(days=dur_sig)).strftime("%Y-%m-%d %H:%M:%S")
            conn.execute(
                "UPDATE unidades SET estado = 'activa', fecha_inicio = ?, fecha_fin = ? WHERE id = ?",
                (inicio_sig, fin_sig, siguiente["id"]),
            )
            flash(f"Unidad {unidad['numero']} finalizada. Se habilitó automáticamente la Unidad {siguiente['numero']}.", "success")
        else:
            flash(f"Unidad {unidad['numero']} marcada como completada.", "success")

    conn.commit()
    conn.close()
    return redirect(url_for("panel_admin", tab="unidades"))


@app.route("/admin/subir_material", methods=["POST"])
@login_required(rol="admin")
def subir_material():
    unidad_id = int(request.form.get("unidad_id"))
    titulo = request.form.get("titulo", "").strip()
    tipo = request.form.get("tipo", "Documento / Guía").strip()
    enlace = request.form.get("enlace", "").strip() or None
    archivo_file = request.files.get("archivo")
    nombre_archivo = None

    if not titulo:
        flash("El título del material es obligatorio.", "error")
        return redirect(url_for("panel_admin", tab="materiales"))

    if archivo_file and archivo_file.filename:
        nombre_seguro = secure_filename(archivo_file.filename)
        archivo_file.save(os.path.join(app.config["UPLOAD_FOLDER"], nombre_seguro))
        nombre_archivo = nombre_seguro

    conn = get_db()
    conn.execute(
        "INSERT INTO materiales (unidad_id, titulo, tipo, archivo, enlace) VALUES (?, ?, ?, ?, ?)",
        (unidad_id, titulo, tipo, nombre_archivo, enlace),
    )
    conn.commit()
    conn.close()
    flash("Material agregado a la unidad.", "success")
    return redirect(url_for("panel_admin", tab="materiales"))


@app.route("/admin/crear_examen", methods=["POST"])
@login_required(rol="admin")
def crear_examen():
    unidad_id = int(request.form.get("unidad_id"))
    titulo = request.form.get("titulo", "").strip()
    duracion_min = int(request.form.get("duracion_min", 15))

    if not titulo:
        flash("El título del examen es obligatorio.", "error")
        return redirect(url_for("panel_admin", tab="examenes"))

    conn = get_db()
    conn.execute(
        "INSERT INTO examenes (unidad_id, titulo, duracion_min, activo) VALUES (?, ?, ?, 1)",
        (unidad_id, titulo, max(1, duracion_min)),
    )
    conn.commit()
    conn.close()
    flash("Examen creado. Ahora puedes agregarle preguntas.", "success")
    return redirect(url_for("panel_admin", tab="examenes"))


@app.route("/admin/agregar_pregunta", methods=["POST"])
@login_required(rol="admin")
def agregar_pregunta():
    examen_id = int(request.form.get("examen_id"))
    tipo = request.form.get("tipo", "seleccion")
    enunciado = request.form.get("enunciado", "").strip()
    opciones = request.form.get("opciones", "").strip() if tipo == "seleccion" else ""
    respuesta_correcta = request.form.get("respuesta_correcta", "").strip()

    if not enunciado or not respuesta_correcta:
        flash("Completa el enunciado y la respuesta correcta.", "error")
        return redirect(url_for("panel_admin", tab="examenes"))

    conn = get_db()
    conn.execute(
        "INSERT INTO preguntas (examen_id, tipo, enunciado, opciones, respuesta_correcta) VALUES (?, ?, ?, ?, ?)",
        (examen_id, tipo, enunciado, opciones, respuesta_correcta),
    )
    conn.commit()
    conn.close()
    flash("Pregunta agregada al examen.", "success")
    return redirect(url_for("panel_admin", tab="examenes"))


@app.route("/descargar/<path:filename>")
@login_required()
def descargar_material(filename):
    return send_from_directory(app.config["UPLOAD_FOLDER"], filename, as_attachment=True)


@app.route("/estudiante")
@login_required(rol="estudiante")
def panel_estudiante():
    conn = get_db()
    sincronizar_cronograma_unidades(conn)

    unidades = conn.execute("SELECT * FROM unidades ORDER BY numero ASC, id ASC").fetchall()
    materiales_rows = conn.execute("SELECT * FROM materiales ORDER BY id DESC").fetchall()
    examenes_rows = conn.execute("SELECT * FROM examenes WHERE activo = 1 ORDER BY id DESC").fetchall()
    mis_resultados = conn.execute(
        "SELECT * FROM resultados_examen WHERE estudiante_id = ?",
        (session["usuario_id"],),
    ).fetchall()
    conn.close()

    materiales_por_unidad = {}
    for m in materiales_rows:
        materiales_por_unidad.setdefault(m["unidad_id"], []).append(m)

    examenes_por_unidad = {}
    for e in examenes_rows:
        examenes_por_unidad.setdefault(e["unidad_id"], []).append(e)

    resultados_por_examen = {}
    for r in mis_resultados:
        item = dict(r)
        item["tiempo_formateado"] = formatear_duracion(r["tiempo_segundos"])
        resultados_por_examen[r["examen_id"]] = item

    return render_template(
        "estudiante.html",
        nombre=session.get("nombre"),
        unidades=unidades,
        materiales_por_unidad=materiales_por_unidad,
        examenes_por_unidad=examenes_por_unidad,
        resultados_por_examen=resultados_por_examen,
    )


@app.route("/examen/<int:examen_id>")
@login_required(rol="estudiante")
def ver_examen(examen_id):
    conn = get_db()
    sincronizar_cronograma_unidades(conn)

    examen = conn.execute("""
        SELECT e.*, u.estado AS unidad_estado, u.numero AS unidad_num, u.titulo AS unidad_titulo
        FROM examenes e
        JOIN unidades u ON e.unidad_id = u.id
        WHERE e.id = ? AND e.activo = 1
    """, (examen_id,)).fetchone()

    if not examen:
        conn.close()
        flash("El examen no existe o no está activo.", "error")
        return redirect(url_for("panel_estudiante"))

    if examen["unidad_estado"] != "activa":
        conn.close()
        flash("Esta evaluación pertenece a una unidad no habilitada actualmente.", "warning")
        return redirect(url_for("panel_estudiante"))

    preguntas_rows = conn.execute("SELECT * FROM preguntas WHERE examen_id = ? ORDER BY id ASC", (examen_id,)).fetchall()
    conn.close()

    session[f"inicio_examen_{examen_id}"] = datetime.now().timestamp()

    preguntas = []
    for p in preguntas_rows:
        lista_ops = [op.strip() for op in (p["opciones"] or "").split("|") if op.strip()]
        preguntas.append({
            "id": p["id"],
            "tipo": p["tipo"],
            "enunciado": p["enunciado"],
            "opciones": lista_ops,
        })

    return render_template("examen.html", nombre=session.get("nombre"), examen=examen, preguntas=preguntas)


@app.route("/examen/<int:examen_id>/enviar", methods=["POST"])
@login_required(rol="estudiante")
def enviar_examen(examen_id):
    data = request.get_json(silent=True) or {}
    respuestas = data.get("respuestas", {})
    salidas_pestana = int(data.get("salidas_pestana", 0))
    eventos_copiar_pegar = int(data.get("eventos_copiar_pegar", 0))

    clave_inicio = f"inicio_examen_{examen_id}"
    inicio_ts = session.pop(clave_inicio, None)
    if inicio_ts:
        tiempo_segundos = max(1, int(datetime.now().timestamp() - float(inicio_ts)))
    else:
        tiempo_segundos = max(0, int(data.get("tiempo_segundos", 0)))

    conn = get_db()
    preguntas = conn.execute("SELECT * FROM preguntas WHERE examen_id = ?", (examen_id,)).fetchall()

    correctas = 0
    total = len(preguntas)
    for p in preguntas:
        enviada = str(respuestas.get(str(p["id"]), "")).strip().lower()
        esperada = str(p["respuesta_correcta"]).strip().lower()
        if enviada and enviada == esperada:
            correctas += 1

    puntaje = round((correctas / total) * 20, 2) if total > 0 else 0.0

    motivos = []
    if salidas_pestana >= 3:
        motivos.append(f"{salidas_pestana} salidas de pestaña")
    if eventos_copiar_pegar >= 2:
        motivos.append(f"{eventos_copiar_pegar} eventos de copiar/pegar")
    if total >= 3 and tiempo_segundos < (total * 8):
        motivos.append("envío muy rápido para el número de preguntas")

    sospecha_ia = 1 if motivos else 0
    motivo_texto = " | ".join(motivos) if motivos else "Comportamiento normal"

    conn.execute("""
        INSERT INTO resultados_examen
            (examen_id, estudiante_id, puntaje, tiempo_segundos, salidas_pestana, eventos_copiar_pegar, sospecha_ia, motivo_alerta)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        examen_id,
        session["usuario_id"],
        puntaje,
        tiempo_segundos,
        salidas_pestana,
        eventos_copiar_pegar,
        sospecha_ia,
        motivo_texto,
    ))
    conn.commit()
    conn.close()

    return jsonify({
        "ok": True,
        "puntaje": puntaje,
        "correctas": correctas,
        "total": total,
        "tiempo_formateado": formatear_duracion(tiempo_segundos),
        "sospecha_ia": sospecha_ia,
        "redirect_url": url_for("panel_estudiante"),
    })


if __name__ == "__main__":
    init_db()
    app.run(debug=True)