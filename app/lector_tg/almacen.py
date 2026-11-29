"""Almacén de mensajes: SQLite propio (telegram/mensajes.db) y fotos en disco. Todo idempotente por (chat_id, message_id)."""
import datetime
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
CREATE TABLE IF NOT EXISTS chats_vistos (        -- solo la identidad del chat (nada de su contenido), para configurar la lista permitida
    chat_id INTEGER PRIMARY KEY, titulo TEXT, tipo TEXT, visto_utc TEXT NOT NULL, mensajes INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS estado (clave TEXT PRIMARY KEY, valor TEXT NOT NULL);
"""


def ahora_utc():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def iso(dt):
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Almacen:
    def __init__(self, carpeta):
        self.carpeta = carpeta
        os.makedirs(os.path.join(carpeta, "fotos"), exist_ok=True)
        self.con = sqlite3.connect(os.path.join(carpeta, "mensajes.db"), isolation_level=None, timeout=30)
        self.con.row_factory = sqlite3.Row
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA synchronous=FULL")
        self.con.executescript(ESQUEMA)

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
        self.con.execute("UPDATE mensajes SET texto=?, adjunto=?, file_id=?, foto=?, foto_error=?, editado=1, editado_utc=?, "
                         "update_id=?, procesado=0 WHERE chat_id=? AND message_id=?",
                         (d["texto"], d["adjunto"], d["file_id"], d["foto"], d["foto_error"], d["editado_utc"], d["update_id"],
                          previo["chat_id"], previo["message_id"]))

    def fotos_sin_descargar(self, limite=20):
        return self.con.execute("SELECT * FROM mensajes WHERE file_id IS NOT NULL AND foto IS NULL "
                                "AND (foto_error IS NULL OR foto_error NOT LIKE 'grande%') ORDER BY enviado_utc LIMIT ?", (limite,)).fetchall()

    def poner_foto(self, chat_id, message_id, ruta, error=None):
        self.con.execute("UPDATE mensajes SET foto=?, foto_error=? WHERE chat_id=? AND message_id=?", (ruta, error, chat_id, message_id))

    def ruta_foto(self, ruta_relativa):
        return os.path.join(self.carpeta, ruta_relativa)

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
            if any(m["file_id"] and not m["foto"] and not (m["foto_error"] or "").startswith("grande") for m in miembros):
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

    # ---- retención
    def purgar(self, dias, ahora=None):
        """Borra mensajes YA procesados con más de `dias` días (y sus fotos). Lo pendiente nunca se borra."""
        corte = iso((ahora or ahora_utc()) - datetime.timedelta(days=dias))
        viejos = self.con.execute("SELECT chat_id, message_id, foto FROM mensajes WHERE procesado=1 AND enviado_utc < ?", (corte,)).fetchall()
        for v in viejos:
            if v["foto"]:
                try:
                    os.remove(self.ruta_foto(v["foto"]))
                except OSError:
                    pass
            self.con.execute("DELETE FROM ediciones WHERE chat_id=? AND message_id=?", (v["chat_id"], v["message_id"]))
            self.con.execute("DELETE FROM mensajes WHERE chat_id=? AND message_id=?", (v["chat_id"], v["message_id"]))
        return len(viejos)
