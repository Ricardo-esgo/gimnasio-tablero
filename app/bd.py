"""Base de datos SQLite de los KPIs del gimnasio: esquema, conexión, versión y respaldos.

Tablas de datos (lo que alimenta los KPIs):
  ingresos   un registro por cierre: fecha, turno, personal, mem_* (membresías), mer_* (mercancías), excedente,
             total (lo calcula la propia base: suma de los cinco montos), revisado (0 = pendiente, 1 = aprobado)
             y estado (semáforo de la situación del registro: verde = coherente, amarillo = inconsistencia leve, rojo = grave).
  egresos    un registro por gasto: fecha, personal, tipo, concepto, efectivo, electronico, total (calculado), revisado, estado.
  metas      periodo ('estandar' o AAAA-MM), meta_ingresos, meta_socios, notas, lectura.
  usuarios   user, pass (SHA-256), perfil (admin|user|invitado), activo y los datos de nómina (todos opcionales): turno (M|V),
             nombre_telegram (único), nomina (monto semanal), dia_pago (día de la semana) y bono (monto mensual).
  gastos_recurrentes  pagos periódicos que no son nómina: tipo, concepto, monto, forma_pago, periodicidad, dia_semana, primera_fecha, activo.
Tablas de apoyo:
  bitacora   de dónde vino cada registro cargado por la API (estado verde/amarillo/rojo, observaciones, mensajes de origen).
  historial  copia de lo que había antes de cada cambio hecho desde la pantalla de Revisión y Usuarios.
  pagos_automaticos  lo que ya generó (o está reintentando) el proceso diario de pagos: una fila por pago, con su llave única.
  ajustes    pares clave/valor internos (p. ej. el día de la última corrida del proceso de pagos).
"""
import datetime
import glob
import os
import sqlite3

VERSION_ESQUEMA = 3   # 2: columna estado (semáforo) en ingresos y egresos · 3: usuarios con nómina y perfil invitado, gastos_recurrentes, pagos_automaticos, ajustes

ESQUEMA = """
CREATE TABLE IF NOT EXISTS ingresos (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha            DATE NOT NULL CHECK (fecha GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    turno            TEXT NOT NULL CHECK (length(turno) BETWEEN 1 AND 4),
    personal         TEXT NOT NULL CHECK (length(personal) > 0),
    mem_efectivo     REAL NOT NULL DEFAULT 0,
    mem_electronico  REAL NOT NULL DEFAULT 0,
    mer_efectivo     REAL NOT NULL DEFAULT 0,
    mer_electronico  REAL NOT NULL DEFAULT 0,
    excedente        REAL NOT NULL DEFAULT 0,
    total            REAL GENERATED ALWAYS AS (ROUND(mem_efectivo + mem_electronico + mer_efectivo + mer_electronico + excedente, 2)) STORED,
    revisado         BIT NOT NULL DEFAULT 0 CHECK (revisado IN (0, 1)),
    estado           TEXT NOT NULL DEFAULT 'verde' CHECK (estado IN ('verde', 'amarillo', 'rojo'))
);
CREATE INDEX IF NOT EXISTS ix_ingresos_fecha ON ingresos(fecha, turno);

CREATE TABLE IF NOT EXISTS egresos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    fecha       DATE NOT NULL CHECK (fecha GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    personal    TEXT NOT NULL CHECK (length(personal) > 0),
    tipo        TEXT NOT NULL CHECK (length(tipo) > 0),
    concepto    TEXT NOT NULL DEFAULT '',
    efectivo    REAL NOT NULL DEFAULT 0,
    electronico REAL NOT NULL DEFAULT 0,
    total       REAL GENERATED ALWAYS AS (ROUND(efectivo + electronico, 2)) STORED,
    revisado    BIT NOT NULL DEFAULT 0 CHECK (revisado IN (0, 1)),
    estado      TEXT NOT NULL DEFAULT 'verde' CHECK (estado IN ('verde', 'amarillo', 'rojo'))
);
CREATE INDEX IF NOT EXISTS ix_egresos_fecha ON egresos(fecha);

CREATE TABLE IF NOT EXISTS metas (
    periodo       TEXT PRIMARY KEY,
    meta_ingresos REAL,
    meta_socios   REAL,
    notas         TEXT,
    lectura       TEXT
);

CREATE TABLE IF NOT EXISTS usuarios (
    "user"          TEXT PRIMARY KEY COLLATE NOCASE,
    "pass"          TEXT NOT NULL DEFAULT '',
    perfil          TEXT CHECK (perfil IS NULL OR perfil IN ('admin', 'user', 'invitado')),
    activo          BIT NOT NULL DEFAULT 0 CHECK (activo IN (0, 1)),
    turno           TEXT CHECK (turno IS NULL OR turno IN ('M', 'V')),
    nombre_telegram TEXT COLLATE NOCASE CHECK (nombre_telegram IS NULL OR length(nombre_telegram) BETWEEN 1 AND 60),
    nomina          REAL CHECK (nomina IS NULL OR (nomina > 0 AND nomina <= 1000000)),
    dia_pago        TEXT CHECK (dia_pago IS NULL OR dia_pago IN ('lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo')),
    bono            REAL CHECK (bono IS NULL OR (bono > 0 AND bono <= 1000000)),
    CHECK (activo = 0 OR (length("user") > 0 AND perfil IS NOT NULL AND length("pass") = 64)),
    CHECK (nomina IS NULL OR dia_pago IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS ix_usuarios_telegram ON usuarios(nombre_telegram) WHERE nombre_telegram IS NOT NULL;

CREATE TABLE IF NOT EXISTS gastos_recurrentes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo          TEXT NOT NULL CHECK (length(tipo) > 0),
    concepto      TEXT NOT NULL CHECK (length(concepto) > 0),
    monto         NUMERIC NOT NULL CHECK (monto > 0 AND monto <= 1000000),
    forma_pago    TEXT NOT NULL CHECK (forma_pago IN ('efectivo', 'electronico')),
    periodicidad  TEXT NOT NULL CHECK (periodicidad IN ('diario', 'semanal', 'quincenal', 'mensual', 'bimensual', 'trimestral', 'anual')),
    dia_semana    TEXT CHECK (dia_semana IS NULL OR dia_semana IN ('lunes', 'martes', 'miércoles', 'jueves', 'viernes', 'sábado', 'domingo')),
    primera_fecha DATE CHECK (primera_fecha IS NULL OR primera_fecha GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    activo        BIT NOT NULL DEFAULT 1 CHECK (activo IN (0, 1)),
    creado        TEXT NOT NULL DEFAULT '',
    CHECK (periodicidad <> 'semanal' OR dia_semana IS NOT NULL),
    CHECK (periodicidad IN ('diario', 'semanal') OR primera_fecha IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS pagos_automaticos (
    clave        TEXT PRIMARY KEY,
    origen       TEXT NOT NULL,
    descripcion  TEXT NOT NULL DEFAULT '',
    fecha_pago   DATE NOT NULL,
    estado       TEXT NOT NULL CHECK (estado IN ('generado', 'pendiente', 'abandonado', 'omitido')),
    intentos     INTEGER NOT NULL DEFAULT 0,
    ultimo_dia   TEXT,
    ultimo_error TEXT,
    avisado      BIT NOT NULL DEFAULT 0,
    egreso_id    INTEGER,
    actualizado  TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS ajustes (
    clave TEXT PRIMARY KEY,
    valor TEXT
);

CREATE TABLE IF NOT EXISTS bitacora (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    hora        TEXT NOT NULL,
    tabla       TEXT NOT NULL CHECK (tabla IN ('ingresos', 'egresos')),
    registro_id INTEGER,
    id_origen   TEXT NOT NULL,
    huella      TEXT NOT NULL,
    estado      TEXT NOT NULL DEFAULT 'verde' CHECK (estado IN ('verde', 'amarillo', 'rojo')),
    observaciones TEXT,
    fuente      TEXT,
    UNIQUE (tabla, id_origen)
);
CREATE INDEX IF NOT EXISTS ix_bitacora_registro ON bitacora(tabla, registro_id);

CREATE TABLE IF NOT EXISTS historial (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    hora     TEXT NOT NULL,
    usuario  TEXT NOT NULL,
    tabla    TEXT NOT NULL,
    registro TEXT NOT NULL,
    accion   TEXT NOT NULL,
    antes    TEXT,
    despues  TEXT
);
CREATE INDEX IF NOT EXISTS ix_historial_registro ON historial(tabla, registro);
"""


def ahora_iso(reloj=None):
    t = reloj() if reloj else datetime.datetime.now()
    return t.strftime("%Y-%m-%d %H:%M:%S")


def conectar(ruta, solo_lectura=False, espera_s=15):
    """Abre la base con transacciones manuales (BEGIN IMMEDIATE). Escritura: WAL + claves foráneas."""
    if solo_lectura:
        con = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True, timeout=espera_s, isolation_level=None)
    else:
        con = sqlite3.connect(ruta, timeout=espera_s, isolation_level=None)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA synchronous=FULL")
    con.execute("PRAGMA foreign_keys=ON")
    con.execute(f"PRAGMA busy_timeout={int(espera_s * 1000)}")
    con.row_factory = sqlite3.Row
    return con


def _tabla_existe(con, nombre):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (nombre,)).fetchone() is not None


def _columnas(con, tabla):
    return {r[1] for r in con.execute(f'PRAGMA table_info("{tabla}")')}


def _pasar_usuarios(con):
    """v3: la tabla usuarios cambia (perfil invitado y datos de nómina). SQLite no permite cambiar un CHECK, así que se rehace:
    la vieja se renombra, el esquema crea la nueva y se copian las filas. Si se interrumpe a la mitad, la siguiente corrida termina la copia."""
    if _tabla_existe(con, "usuarios") and "nombre_telegram" not in _columnas(con, "usuarios") and not _tabla_existe(con, "usuarios_v2"):
        con.execute("ALTER TABLE usuarios RENAME TO usuarios_v2")
    con.executescript(ESQUEMA)
    if _tabla_existe(con, "usuarios_v2"):
        con.execute("BEGIN IMMEDIATE")
        try:
            con.execute('INSERT OR IGNORE INTO usuarios("user","pass",perfil,activo) SELECT "user","pass",perfil,activo FROM usuarios_v2')
            con.execute("DROP TABLE usuarios_v2")
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise


def iniciar(ruta):
    """Crea la carpeta y las tablas que falten, y deja anotada la versión del esquema."""
    os.makedirs(os.path.dirname(os.path.abspath(ruta)), exist_ok=True)
    con = conectar(ruta)
    try:
        _pasar_usuarios(con)
        version = con.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            con.execute(f"PRAGMA user_version = {VERSION_ESQUEMA}")
        elif version < VERSION_ESQUEMA:
            _migrar(con, version)
    finally:
        con.close()


def _migrar(con, desde):
    """Lleva una base de una versión anterior a la actual. Cada paso es seguro de repetir."""
    if desde < 2:
        # v2: columna estado en ingresos y egresos. Lo ya cargado por la API conserva el semáforo que dejó en la bitácora.
        for tabla in ("ingresos", "egresos"):
            if "estado" not in {r[1] for r in con.execute(f"PRAGMA table_info({tabla})")}:
                con.execute(f"ALTER TABLE {tabla} ADD COLUMN estado TEXT NOT NULL DEFAULT 'verde' "
                            "CHECK (estado IN ('verde', 'amarillo', 'rojo'))")
            con.execute(f"UPDATE {tabla} SET estado = (SELECT b.estado FROM bitacora b WHERE b.tabla = ? AND b.registro_id = {tabla}.id) "
                        f"WHERE EXISTS (SELECT 1 FROM bitacora b WHERE b.tabla = ? AND b.registro_id = {tabla}.id)", (tabla, tabla))
    con.execute(f"PRAGMA user_version = {VERSION_ESQUEMA}")


def respaldar(ruta, carpeta, conservar=14, reloj=None):
    """Copia consistente de la base (API de respaldo de SQLite, segura con la base en uso)."""
    os.makedirs(carpeta, exist_ok=True)
    t = reloj() if reloj else datetime.datetime.now()
    n = 0
    while True:   # el sufijo evita pisar dos respaldos del mismo segundo y mantiene el orden por nombre
        destino = os.path.join(carpeta, "kpis-" + t.strftime("%Y%m%d-%H%M%S") + f"-{n:02d}.db")
        if not os.path.exists(destino):
            break
        n += 1
    origen = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True)
    try:
        copia = sqlite3.connect(destino)
        try:
            origen.backup(copia)
        finally:
            copia.close()
    finally:
        origen.close()
    rotar(carpeta, "kpis-*.db", conservar)
    return destino


def rotar(carpeta, patron, conservar):
    viejos = sorted(glob.glob(os.path.join(carpeta, patron)))
    for v in (viejos[:-conservar] if conservar > 0 else []):
        try:
            os.remove(v)
        except OSError:
            pass
