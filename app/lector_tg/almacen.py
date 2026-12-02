"""Almacén de mensajes: SQLite propio (telegram/mensajes.db) y fotos en disco. Todo idempotente por (chat_id, message_id)."""
import datetime
import json
import os
import sqlite3

ESQUEMA = """
CREATE TABLE IF NOT EXISTS mensajes (
    chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
    grupo TEXT NOT NULL,
    update_id INTEGER NOT NULL,
    enviado_utc TEXT NOT NULL, enviado_local TEXT NOT NULL,
    usuario_id INTEGER, usuario TEXT, username TEXT,
    texto TEXT NOT NULL DEFAULT '',
    adjunto TEXT,                       -- photo | document | video | voice ... (lo que traiga además del texto)
    file_id TEXT, foto TEXT,            -- foto: ruta relativa a telegram/ cuando ya se descargó
    foto_error TEXT,
    media_group_id TEXT, responde_a INTEGER,
    editado INTEGER NOT NULL DEFAULT 0, editado_utc TEXT,
    procesado INTEGER NOT NULL DEFAULT 0,
    error_lectura TEXT,                 -- lo anota la lectura (H2) si no pudo registrar este mensaje
    alertado_utc TEXT,                  -- cuándo se avisó que llevaba demasiado sin registrarse
    recibido_utc TEXT NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS ix_msg_pendiente ON mensajes (procesado, enviado_utc);
CREATE TABLE IF NOT EXISTS ediciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
    editado_utc TEXT NOT NULL, texto_anterior TEXT, foto_anterior TEXT
);
CREATE TABLE IF NOT EXISTS enviados (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, message_id INTEGER,
    responde_a INTEGER, texto TEXT NOT NULL, enviado_utc TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS salida (               -- lo que otros contenedores (la lectura) piden que el bot escriba; solo el receptor tiene el token
    id INTEGER PRIMARY KEY AUTOINCREMENT, alias TEXT NOT NULL, texto TEXT NOT NULL,
    responde_a INTEGER, mencionar TEXT, creado_utc TEXT NOT NULL, enviado_utc TEXT, error TEXT, message_id_enviado INTEGER,
    botones TEXT,                       -- JSON [[[etiqueta, dato], ...], ...]: filas de botones bajo el mensaje (opcional)
    solo_usuario INTEGER                -- id de Telegram de la única persona cuyos botones valen (opcional)
);
CREATE TABLE IF NOT EXISTS pulsaciones (          -- botones que alguien pulsó en un mensaje del bot (las guarda el receptor, las lee la lectura)
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,   -- message_id = el mensaje del bot
    dato TEXT NOT NULL, etiqueta TEXT, usuario_id INTEGER, recibido_utc TEXT NOT NULL, procesada INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS aclaraciones (         -- conversaciones del bot con el autor de un reporte (ver lector_ia/aclarar.py)
    chat_id INTEGER NOT NULL, clave INTEGER NOT NULL,                 -- clave = primer mensaje del reporte
    estado TEXT NOT NULL,                                             -- esperando | respondida | vencida | cerrada (gastos: esperando | listo | cerrada | error)
    ronda INTEGER NOT NULL DEFAULT 0, datos TEXT NOT NULL DEFAULT '{}',
    creado_utc TEXT NOT NULL, actualizado_utc TEXT NOT NULL,
    PRIMARY KEY (chat_id, clave)
);
CREATE TABLE IF NOT EXISTS chats_vistos (        -- solo la identidad del chat (nada de su contenido), para configurar la lista permitida
    chat_id INTEGER PRIMARY KEY, titulo TEXT, tipo TEXT, visto_utc TEXT NOT NULL, mensajes INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS estado (clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS registro_errores (    -- reportes que no se pudieron registrar en el tablero; los ve y reenvía un admin en Revisión («error tablero»)
    chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,           -- primer mensaje del reporte
    tipo TEXT NOT NULL DEFAULT 'cierre',                             -- cierre | gasto
    fecha TEXT, personal TEXT, total REAL,
    detalle TEXT NOT NULL DEFAULT '[]',                              -- JSON: [{fecha, turno, total}] de cada cierre del reporte
    estado TEXT NOT NULL,                                            -- reintentando | error
    intentos INTEGER NOT NULL DEFAULT 0, motivo TEXT, siguiente_utc TEXT,
    reenviar INTEGER NOT NULL DEFAULT 0,                             -- 1 = un admin pidió reintentar ya; la lectura lo atiende en su siguiente vuelta
    creado_utc TEXT NOT NULL, actualizado_utc TEXT NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);
"""


def ahora_utc():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def iso(dt):
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Almacen:
    def __init__(self, carpeta, fotos=None):
        """`carpeta`: mensajes.db y el latido. `fotos`: dónde se guardan las imágenes (por omisión, carpeta/fotos); puede estar en
        otro disco, por ejemplo uno de datos de usuario, sin tocar nada más."""
        self.carpeta = carpeta
        self.raiz_fotos = fotos or os.path.join(carpeta, "fotos")
        os.makedirs(self.raiz_fotos, exist_ok=True)
        self.con = sqlite3.connect(os.path.join(carpeta, "mensajes.db"), isolation_level=None, timeout=30)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA synchronous=FULL")
        self.con.executescript(ESQUEMA)
        for col in ("error_lectura", "alertado_utc"):          # bases creadas con una versión anterior
            if col not in [r["name"] for r in self.con.execute("PRAGMA table_info(mensajes)")]:
                self.con.execute(f"ALTER TABLE mensajes ADD COLUMN {col} TEXT")
        columnas_salida = [r["name"] for r in self.con.execute("PRAGMA table_info(salida)")]
        for col, tipo in (("message_id_enviado", "INTEGER"), ("botones", "TEXT"), ("solo_usuario", "INTEGER")):
            if col not in columnas_salida:
                self.con.execute(f"ALTER TABLE salida ADD COLUMN {col} {tipo}")
        if "transcripcion" not in [r["name"] for r in self.con.execute("PRAGMA table_info(mensajes)")]:
            self.con.execute("ALTER TABLE mensajes ADD COLUMN transcripcion TEXT")      # lo que dijo una nota de voz (la escribe la lectura)
        if "clase" not in [r["name"] for r in self.con.execute("PRAGMA table_info(mensajes)")]:
            self.con.execute("ALTER TABLE mensajes ADD COLUMN clase TEXT")              # de qué trata una imagen: cierre | gasto | otra (la escribe la lectura al llegar)

    # ---- estado (último update_id procesado)
    def ultimo_update(self):
        r = self.con.execute("SELECT valor FROM estado WHERE clave='ultimo_update'").fetchone()
        return int(r["valor"]) if r else 0

    def guardar_ultimo_update(self, uid):
        self.con.execute("INSERT INTO estado (clave, valor) VALUES ('ultimo_update', ?) "
                         "ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor WHERE CAST(excluded.valor AS INTEGER) > CAST(valor AS INTEGER)",
                         (str(uid),))

    # ---- chats vistos
    def chat_visto(self, chat_id, titulo, tipo):
        self.con.execute("INSERT INTO chats_vistos (chat_id, titulo, tipo, visto_utc, mensajes) VALUES (?,?,?,?,1) "
                         "ON CONFLICT(chat_id) DO UPDATE SET titulo=excluded.titulo, tipo=excluded.tipo, "
                         "visto_utc=excluded.visto_utc, mensajes=mensajes+1", (chat_id, titulo, tipo, iso(ahora_utc())))

    def es_chat_nuevo(self, chat_id):
        return self.con.execute("SELECT 1 FROM chats_vistos WHERE chat_id=?", (chat_id,)).fetchone() is None

    # ---- mensajes
    def mensaje(self, chat_id, message_id):
        return self.con.execute("SELECT * FROM mensajes WHERE chat_id=? AND message_id=?", (chat_id, message_id)).fetchone()

    def guardar_nuevo(self, d):
        cols = ["chat_id", "message_id", "grupo", "update_id", "enviado_utc", "enviado_local", "usuario_id", "usuario", "username",
                "texto", "adjunto", "file_id", "foto", "foto_error", "media_group_id", "responde_a", "editado", "editado_utc", "recibido_utc"]
        d = dict(d, recibido_utc=iso(ahora_utc()))
        self.con.execute(f"INSERT OR IGNORE INTO mensajes ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                         [d.get(c) if c not in ("editado",) else int(d.get(c) or 0) for c in cols])

    def guardar_edicion(self, previo, d):
        """Registra la versión anterior y deja el mensaje con su contenido nuevo, otra vez pendiente de procesar."""
        self.con.execute("INSERT INTO ediciones (chat_id, message_id, editado_utc, texto_anterior, foto_anterior) VALUES (?,?,?,?,?)",
                         (previo["chat_id"], previo["message_id"], d["editado_utc"], previo["texto"], previo["foto"]))
        self.con.execute("UPDATE mensajes SET texto=?, adjunto=?, file_id=?, foto=?, foto_error=?, clase=NULL, editado=1, editado_utc=?, "
                         "update_id=?, procesado=0 WHERE chat_id=? AND message_id=?",
                         (d["texto"], d["adjunto"], d["file_id"], d["foto"], d["foto_error"], d["editado_utc"], d["update_id"],
                          previo["chat_id"], previo["message_id"]))

    def fotos_sin_descargar(self, limite=20):
        return self.con.execute("SELECT * FROM mensajes WHERE file_id IS NOT NULL AND foto IS NULL "
                                "AND (foto_error IS NULL OR (foto_error NOT LIKE 'grande%' AND foto_error != 'purgada')) ORDER BY enviado_utc LIMIT ?", (limite,)).fetchall()

    def guardar_transcripcion(self, chat_id, message_id, transcripcion, texto=None):
        """Lo que dijo una nota de voz. Con `texto` ese pasa a ser el texto del mensaje (para que todo lo demás lo lea como si lo hubieran escrito);
        una transcripción vacía quiere decir «no se entendió»."""
        self.con.execute("UPDATE mensajes SET transcripcion=?, texto=COALESCE(?, texto) WHERE chat_id=? AND message_id=?", (transcripcion, texto, chat_id, message_id))

    def guardar_clase(self, chat_id, message_id, clase):
        self.con.execute("UPDATE mensajes SET clase=? WHERE chat_id=? AND message_id=?", (clase, chat_id, message_id))

    def poner_foto(self, chat_id, message_id, ruta, error=None):
        self.con.execute("UPDATE mensajes SET foto=?, foto_error=? WHERE chat_id=? AND message_id=?", (ruta, error, chat_id, message_id))

    def ruta_foto(self, ruta_relativa):
        """En la base la ruta siempre empieza con «fotos/»; aquí se traduce al lugar real (otro disco, si se configuró)."""
        if ruta_relativa == "fotos" or ruta_relativa.startswith("fotos" + os.sep):
            return os.path.join(self.raiz_fotos, ruta_relativa[len("fotos"):].lstrip(os.sep))
        return os.path.join(self.carpeta, ruta_relativa)

    def tamano_fotos(self):
        total = 0
        for raiz, _, nombres in os.walk(self.raiz_fotos):
            for n in nombres:
                try:
                    total += os.path.getsize(os.path.join(raiz, n))
                except OSError:
                    pass
        return total

    def purgar_por_tamano(self, maximo_bytes, todo=False):
        """Tope de espacio: si las fotos pasan de `maximo_bytes`, borra primero las más viejas YA procesadas (con `todo`, también las
        no procesadas). El mensaje y su texto se quedan, marcados «purgada». Devuelve (fotos_borradas, tamano_final)."""
        tam = self.tamano_fotos()
        if tam <= maximo_bytes:
            return 0, tam
        borradas = 0
        filtro = "" if todo else "procesado=1 AND "
        for f in self.con.execute(f"SELECT chat_id, message_id FROM mensajes WHERE {filtro}foto IS NOT NULL ORDER BY enviado_utc").fetchall():
            tam -= self._borrar_foto(f["chat_id"], f["message_id"])
            borradas += 1
            if tam <= maximo_bytes:
                break
        return borradas, max(tam, 0)

    def _borrar_foto(self, chat_id, message_id):
        r = self.con.execute("SELECT foto FROM mensajes WHERE chat_id=? AND message_id=?", (chat_id, message_id)).fetchone()
        liberado = 0
        if r and r["foto"]:
            ruta = self.ruta_foto(r["foto"])
            try:
                liberado = os.path.getsize(ruta)
                os.remove(ruta)
            except OSError:
                pass
        self.con.execute("UPDATE mensajes SET foto=NULL, foto_error='purgada' WHERE chat_id=? AND message_id=?", (chat_id, message_id))
        return liberado

    # ---- la lectura (H2) avisa que está viva; sin ella no hay a quién esperar
    def latido_lectura(self, ahora=None):
        self.con.execute("INSERT INTO estado (clave, valor) VALUES ('lectura_viva', ?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor",
                         (iso(ahora or ahora_utc()),))

    def lectura_activa(self, ahora=None, minutos=10):
        r = self.con.execute("SELECT valor FROM estado WHERE clave='lectura_viva'").fetchone()
        return bool(r) and r["valor"] >= iso((ahora or ahora_utc()) - datetime.timedelta(minutes=minutos))

    def marcar_error(self, chat_id, message_id, texto):
        self.con.execute("UPDATE mensajes SET error_lectura=? WHERE chat_id=? AND message_id=?", (texto[:300], chat_id, message_id))

    # ---- retención
    def purgar_fotos(self, horas, ahora=None, todo=False):
        """Borra las FOTOS de más de `horas` horas. Solo las de mensajes ya procesados; con `todo` (no hay lectura que las espere),
        también las demás. Los mensajes (texto y datos) se quedan."""
        corte = iso((ahora or ahora_utc()) - datetime.timedelta(hours=horas))
        filtro = "" if todo else "procesado=1 AND "
        filas = self.con.execute(f"SELECT chat_id, message_id FROM mensajes WHERE {filtro}foto IS NOT NULL AND enviado_utc < ?", (corte,)).fetchall()
        for f in filas:
            self._borrar_foto(f["chat_id"], f["message_id"])
        return len(filas)

    def purgar(self, dias, ahora=None, todo=False):
        """Borra mensajes (y sus fotos, si quedaran) con más de `dias` días: solo los ya procesados, o todos con `todo`."""
        corte = iso((ahora or ahora_utc()) - datetime.timedelta(days=dias))
        filtro = "" if todo else "procesado=1 AND "
        viejos = self.con.execute(f"SELECT chat_id, message_id FROM mensajes WHERE {filtro}enviado_utc < ?", (corte,)).fetchall()
        for v in viejos:
            self._borrar_foto(v["chat_id"], v["message_id"])
            self.con.execute("DELETE FROM ediciones WHERE chat_id=? AND message_id=?", (v["chat_id"], v["message_id"]))
            self.con.execute("DELETE FROM mensajes WHERE chat_id=? AND message_id=?", (v["chat_id"], v["message_id"]))
        return len(viejos)

    # ---- mensajes que llevan demasiado sin registrarse
    def sin_registrar_vencidos(self, horas, ahora=None):
        corte = iso((ahora or ahora_utc()) - datetime.timedelta(hours=horas))
        return [dict(f) for f in self.con.execute("SELECT * FROM mensajes WHERE procesado=0 AND enviado_utc < ? ORDER BY enviado_utc", (corte,))]

    def marcar_alertados(self, mensajes, ahora=None):
        for m in mensajes:
            self.con.execute("UPDATE mensajes SET alertado_utc=? WHERE chat_id=? AND message_id=?",
                             (iso(ahora or ahora_utc()), m["chat_id"], m["message_id"]))

    def estado_valor(self, clave):
        r = self.con.execute("SELECT valor FROM estado WHERE clave=?", (clave,)).fetchone()
        return r["valor"] if r else None

    def guardar_estado(self, clave, valor):
        self.con.execute("INSERT INTO estado (clave, valor) VALUES (?, ?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor", (clave, valor))
    # ---- lo que consume la lectura con Claude
    def sin_procesar(self, quietud_seg=10, ahora=None):
        """Grupos de mensajes listos para leer: cada mensaje suelto, o cada álbum completo (lista de mensajes). Un álbum o un
        mensaje se entrega solo cuando lleva `quietud_seg` sin recibir nada nuevo y sus fotos ya están descargadas."""
        ahora = ahora or ahora_utc()
        corte = iso(ahora - datetime.timedelta(seconds=quietud_seg))
        filas = self.con.execute("SELECT * FROM mensajes WHERE procesado=0 ORDER BY enviado_utc, message_id").fetchall()
        grupos, vistos = [], set()
        for f in filas:
            clave = (f["chat_id"], f["media_group_id"]) if f["media_group_id"] else (f["chat_id"], f["message_id"], "solo")
            if clave in vistos:
                continue
            vistos.add(clave)
            if f["media_group_id"]:
                miembros = self.con.execute("SELECT * FROM mensajes WHERE chat_id=? AND media_group_id=? ORDER BY message_id",
                                            (f["chat_id"], f["media_group_id"])).fetchall()
            else:
                miembros = [f]
            if any(m["procesado"] for m in miembros):
                miembros = [m for m in miembros if not m["procesado"]]
            ultimo = max(max(m["recibido_utc"], m["editado_utc"] or "") for m in miembros)
            if ultimo > corte:
                continue
            if any(m["file_id"] and not m["foto"] and not (m["foto_error"] or "").startswith(("grande", "purgada")) for m in miembros):
                continue
            grupos.append([dict(m) for m in miembros])
        return grupos

    def marcar_procesados(self, mensajes):
        for m in mensajes:
            self.con.execute("UPDATE mensajes SET procesado=1 WHERE chat_id=? AND message_id=?", (m["chat_id"], m["message_id"]))

    # ---- lo que el bot manda
    def registrar_envio(self, chat_id, message_id, responde_a, texto):
        self.con.execute("INSERT INTO enviados (chat_id, message_id, responde_a, texto, enviado_utc) VALUES (?,?,?,?,?)",
                         (chat_id, message_id, responde_a, texto, iso(ahora_utc())))

    # ---- cola de salida: la lectura (que no tiene el token) pide, el receptor escribe
    def encolar_salida(self, alias, texto, responde_a=None, mencionar=None, botones=None, solo_usuario=None):
        """`mencionar` = (id de Telegram, nombre) o None. `botones` = filas de [etiqueta, dato] que se muestran bajo el mensaje; `solo_usuario` = a quién
        le valen. Devuelve el id de la salida (para saber después qué mensaje de Telegram fue)."""
        return self.con.execute("INSERT INTO salida (alias, texto, responde_a, mencionar, creado_utc, botones, solo_usuario) VALUES (?,?,?,?,?,?,?)",
                                (alias, texto, responde_a, json.dumps(list(mencionar)) if mencionar else None, iso(ahora_utc()),
                                 json.dumps(botones, ensure_ascii=False) if botones else None, solo_usuario)).lastrowid

    # ---- botones pulsados
    def guardar_pulsacion(self, chat_id, message_id, dato, etiqueta, usuario_id):
        self.con.execute("INSERT INTO pulsaciones (chat_id, message_id, dato, etiqueta, usuario_id, recibido_utc) VALUES (?,?,?,?,?,?)",
                         (chat_id, message_id, dato, etiqueta, usuario_id, iso(ahora_utc())))

    def pulsaciones_nuevas(self, chat_id, message_ids):
        """Botones pulsados (sin atender) en esos mensajes del bot, del más viejo al más nuevo."""
        if not message_ids:
            return []
        marcas = ",".join("?" * len(message_ids))
        return [dict(f) for f in self.con.execute(
            f"SELECT * FROM pulsaciones WHERE procesada=0 AND chat_id=? AND message_id IN ({marcas}) ORDER BY id", (chat_id, *message_ids))]

    def marcar_pulsacion(self, id_):
        self.con.execute("UPDATE pulsaciones SET procesada=1 WHERE id=?", (id_,))

    def salida_por_mensaje(self, alias, message_id):
        f = self.con.execute("SELECT * FROM salida WHERE alias=? AND message_id_enviado=?", (alias, message_id)).fetchone()
        return dict(f) if f else None

    def salida(self, id_):
        f = self.con.execute("SELECT * FROM salida WHERE id=?", (id_,)).fetchone()
        return dict(f) if f else None

    def salidas_pendientes(self, limite=5):
        return [dict(f) for f in self.con.execute("SELECT * FROM salida WHERE enviado_utc IS NULL AND error IS NULL ORDER BY id LIMIT ?", (limite,))]

    def marcar_salida(self, id_, error=None, message_id=None):
        if error:
            self.con.execute("UPDATE salida SET error=? WHERE id=?", (error[:300], id_))
        else:
            self.con.execute("UPDATE salida SET enviado_utc=?, message_id_enviado=? WHERE id=?", (iso(ahora_utc()), message_id, id_))

    # ---- conversaciones de aclaración
    def aclaracion(self, chat_id, clave):
        f = self.con.execute("SELECT * FROM aclaraciones WHERE chat_id=? AND clave=?", (chat_id, clave)).fetchone()
        if not f:
            return None
        d = dict(f)
        d["datos"] = json.loads(d["datos"] or "{}")
        return d

    def aclaracion_guardar(self, chat_id, clave, estado, ronda, datos, ahora=None):
        ahora = iso(ahora or ahora_utc())
        self.con.execute("INSERT INTO aclaraciones (chat_id, clave, estado, ronda, datos, creado_utc, actualizado_utc) VALUES (?,?,?,?,?,?,?) "
                         "ON CONFLICT(chat_id, clave) DO UPDATE SET estado=excluded.estado, ronda=excluded.ronda, datos=excluded.datos, actualizado_utc=excluded.actualizado_utc",
                         (chat_id, clave, estado, ronda, json.dumps(datos, ensure_ascii=False), ahora, ahora))

    def aclaraciones_esperando(self, gasto=False):
        """Conversaciones que esperan respuesta: las de cierres (clave = id del primer mensaje) o, con gasto=True, las de gastos (clave «g<id>»)."""
        return [self.aclaracion(f["chat_id"], f["clave"]) for f in self.con.execute(
            "SELECT chat_id, clave FROM aclaraciones WHERE estado='esperando' AND CAST(clave AS TEXT) " + ("" if gasto else "NOT ") + "LIKE 'g%'")]

    # ---- reportes que no se pudieron registrar (los ve y reenvía un admin en la pantalla Revisión)
    def error_info(self, chat_id, message_id):
        return self.con.execute("SELECT * FROM registro_errores WHERE chat_id=? AND message_id=?", (chat_id, message_id)).fetchone()

    def error_anotar(self, chat_id, message_id, tipo, estado, intentos, motivo, siguiente=None, fecha=None, personal=None, total=None, detalle="[]", ahora=None):
        ahora = iso(ahora or ahora_utc())
        self.con.execute("INSERT INTO registro_errores (chat_id, message_id, tipo, fecha, personal, total, detalle, estado, intentos, motivo, siguiente_utc, "
                         "reenviar, creado_utc, actualizado_utc) VALUES (?,?,?,?,?,?,?,?,?,?,?,0,?,?) "
                         "ON CONFLICT(chat_id, message_id) DO UPDATE SET tipo=excluded.tipo, fecha=excluded.fecha, personal=excluded.personal, total=excluded.total, "
                         "detalle=excluded.detalle, estado=excluded.estado, intentos=excluded.intentos, motivo=excluded.motivo, "
                         "siguiente_utc=excluded.siguiente_utc, reenviar=0, actualizado_utc=excluded.actualizado_utc",
                         (chat_id, message_id, tipo, fecha, personal, total, detalle, estado, intentos, (motivo or "")[:300], siguiente, ahora, ahora))

    def error_quitar(self, chat_id, message_id):
        self.con.execute("DELETE FROM registro_errores WHERE chat_id=? AND message_id=?", (chat_id, message_id))

    def errores_lista(self):
        return [dict(f) for f in self.con.execute("SELECT * FROM registro_errores ORDER BY creado_utc, message_id")]

    def error_pedir_reenvio(self, llaves=None):
        """Marca para reintentar ya los reportes dados [(chat_id, message_id)] o todos (llaves=None). Devuelve cuántos."""
        if llaves is None:
            return self.con.execute("UPDATE registro_errores SET reenviar=1").rowcount
        return sum(self.con.execute("UPDATE registro_errores SET reenviar=1 WHERE chat_id=? AND message_id=?", (c, m)).rowcount for c, m in llaves)

    def errores_por_reenviar(self):
        return [dict(f) for f in self.con.execute("SELECT * FROM registro_errores WHERE reenviar=1")]

    def error_reiniciar(self, chat_id, message_id, ahora=None):
        """Contador de intentos en cero y se vuelve a intentar en la siguiente vuelta."""
        self.con.execute("UPDATE registro_errores SET reenviar=0, intentos=0, estado='reintentando', siguiente_utc=NULL, actualizado_utc=? "
                         "WHERE chat_id=? AND message_id=?", (iso(ahora or ahora_utc()), chat_id, message_id))
        self.con.execute("UPDATE mensajes SET error_lectura=NULL WHERE chat_id=? AND message_id=?", (chat_id, message_id))
