"""Receptor: sondea a Telegram, guarda lo de los chats permitidos y ofrece `enviar` para escribir en ellos."""
import datetime
import json
import os
import re
import sys
import time
import urllib.error

from . import almacen as AL
from . import turnos as TU
from .api import ErrorTelegram, TelegramAPI

ADJUNTOS = ("photo", "document", "video", "video_note", "voice", "audio", "animation", "sticker")


def log(texto):
    print(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {texto}", flush=True)


def leer_chats(texto):
    """'-1001=cierres:cierre,gasto,pago;-1002=operaciones:gasto' -> {-1001: {'alias': 'cierres', 'tipos': [...]}, ...}"""
    chats = {}
    for parte in filter(None, (p.strip() for p in (texto or "").split(";"))):
        m = re.fullmatch(r"(-?\d+)=([\w-]+)(?::([\w,]*))?", parte)
        if not m:
            raise ValueError(f"TG_CHATS: no entiendo «{parte}» (usa id=alias:tipo1,tipo2;id2=alias2:tipo)")
        chats[int(m.group(1))] = {"alias": m.group(2), "tipos": [t for t in (m.group(3) or "").split(",") if t]}
    return chats


class Receptor:
    def __init__(self, api, almacen, chats, zona, dormir=time.sleep, reloj=time.monotonic, espacio_envios=3.1):
        self.api, self.al, self.chats, self.zona = api, almacen, chats, zona
        self.dormir, self.reloj, self.espacio = dormir, reloj, espacio_envios
        self._ultimo_envio = {}

    # ---------- recibir
    def _datos(self, msg, update_id, es_edicion):
        chat = msg["chat"]
        grupo = self.chats[chat["id"]]["alias"]
        adj, file_id = None, None
        if msg.get("photo"):
            adj, file_id = "photo", max(msg["photo"], key=lambda p: (p.get("file_size") or 0, p.get("width", 0) * p.get("height", 0)))["file_id"]
        elif (msg.get("document") or {}).get("mime_type", "").startswith("image/"):
            adj, file_id = "document", msg["document"]["file_id"]
        else:
            adj = next((a for a in ADJUNTOS if msg.get(a)), None)
        enviado = datetime.datetime.fromtimestamp(msg["date"], datetime.timezone.utc)
        editado = datetime.datetime.fromtimestamp(msg["edit_date"], datetime.timezone.utc) if msg.get("edit_date") else None
        usuario = msg.get("from") or {}
        nombre = " ".join(filter(None, [usuario.get("first_name"), usuario.get("last_name")])) or usuario.get("username")
        return {"chat_id": chat["id"], "message_id": msg["message_id"], "grupo": grupo, "update_id": update_id,
                "enviado_utc": AL.iso(enviado), "enviado_local": enviado.astimezone(self.zona).strftime("%Y-%m-%d %H:%M:%S"),
                "usuario_id": usuario.get("id"), "usuario": nombre, "username": usuario.get("username"),
                "texto": msg.get("text") or msg.get("caption") or "", "adjunto": adj, "file_id": file_id, "foto": None, "foto_error": None,
                "media_group_id": msg.get("media_group_id"), "responde_a": (msg.get("reply_to_message") or {}).get("message_id"),
                "editado": 1 if es_edicion else 0, "editado_utc": AL.iso(editado) if editado else (AL.iso(enviado) if es_edicion else None)}

    def _descargar(self, d):
        if not d["file_id"]:
            return
        try:
            datos = self.api.archivo(d["file_id"])
        except (ErrorTelegram, urllib.error.URLError, OSError) as e:
            d["foto_error"] = f"{type(e).__name__}: {e}"[:200]
            return
        if datos is None:
            d["foto_error"] = "grande: pesa más de 20 MB y Telegram no deja descargarla"
            return
        carpeta = os.path.join("fotos", str(d["chat_id"]))
        os.makedirs(self.al.ruta_foto(carpeta), exist_ok=True)
        ruta = os.path.join(carpeta, f"{d['message_id']}_{d['file_id'][-8:]}.jpg")
        with open(self.al.ruta_foto(ruta), "wb") as f:
            f.write(datos)
        d["foto"] = ruta

    def procesar(self, upd):
        msg, es_edicion = upd.get("message"), False
        if not msg:
            msg, es_edicion = upd.get("edited_message"), True
        if not msg:
            return
        chat = msg["chat"]
        if chat["id"] not in self.chats:
            if self.al.es_chat_nuevo(chat["id"]):
                log(f"Chat NO configurado: id={chat['id']} «{chat.get('title') or chat.get('username') or chat.get('first_name')}» "
                    f"({chat.get('type')}). Su contenido se descarta. Para usarlo agrégalo a TG_CHATS.")
            self.al.chat_visto(chat["id"], chat.get("title") or chat.get("username") or chat.get("first_name"), chat.get("type"))
            return
        if (msg.get("from") or {}).get("is_bot"):
            return
        d = self._datos(msg, upd["update_id"], es_edicion)
        previo = self.al.mensaje(d["chat_id"], d["message_id"])
        if previo and upd["update_id"] <= previo["update_id"]:
            return                                               # esta actualización ya se aplicó (reinicio a medias)
        if previo and not es_edicion:
            return
        if previo is None or previo["file_id"] != d["file_id"]:
            self._descargar(d)
        else:
            d["foto"], d["foto_error"] = previo["foto"], previo["foto_error"]
        if previo:
            self.al.guardar_edicion(previo, d)
        else:
            self.al.guardar_nuevo(d)

    def ciclo(self, espera_larga=30):
        """Una vuelta: pide lo nuevo, lo guarda y solo entonces confirma el último update_id."""
        desde = self.al.ultimo_update() + 1
        lote = self.api.actualizaciones(desde, espera_larga)
        for upd in lote:
            self.procesar(upd)
        if lote:
            self.al.guardar_ultimo_update(max(u["update_id"] for u in lote))
        self.reintentar_fotos()
        return len(lote)

    def reintentar_fotos(self):
        for m in self.al.fotos_sin_descargar():
            d = {"file_id": m["file_id"], "chat_id": m["chat_id"], "message_id": m["message_id"], "foto": None, "foto_error": None}
            self._descargar(d)
            if d["foto"] or d["foto_error"]:
                self.al.poner_foto(m["chat_id"], m["message_id"], d["foto"], d["foto_error"])

    # ---------- escribir
    def enviar(self, chat_id, texto, responder_a=None, mencionar=None):
        """Escribe en un chat permitido, respetando unos 20 mensajes por minuto por grupo."""
        if chat_id not in self.chats:
            raise ValueError(f"El chat {chat_id} no está en la lista permitida; no se le escribe.")
        falta = self._ultimo_envio.get(chat_id, -1e9) + self.espacio - self.reloj()
        if falta > 0:
            self.dormir(falta)
        for intento in range(3):
            try:
                r = self.api.enviar(chat_id, texto, responder_a, mencionar)
                break
            except ErrorTelegram as e:
                if e.codigo == 429 and intento < 2:
                    self.dormir((e.reintentar_en or 5) + 1)
                    continue
                raise
        self._ultimo_envio[chat_id] = self.reloj()
        self.al.registrar_envio(chat_id, r.get("message_id"), responder_a, texto)
        return r

    # ---------- vida del servicio
    def latido(self):
        with open(os.path.join(self.al.carpeta, "vivo"), "w") as f:
            f.write(str(int(time.time())))

    def correr(self, conservar_dias=30, parar=lambda: False):
        yo = self.api.quien_soy()
        permitidos = ", ".join(f"{c['alias']} ({i})" for i, c in self.chats.items()) or "ninguno"
        log(f"Conectado como @{yo.get('username')}. Chats permitidos: {permitidos}")
        if not self.chats:
            log("AVISO: TG_CHATS está vacío; solo se registran los chats que escriban al bot para que puedas configurarlos.")
        espera, ultima_purga = 1, 0
        while not parar():
            try:
                self.ciclo()
                self.latido()
                espera = 1
                if time.time() - ultima_purga > 6 * 3600:
                    n = self.al.purgar(conservar_dias)
                    ultima_purga = time.time()
                    if n:
                        log(f"Retención: se borraron {n} mensajes procesados con más de {conservar_dias} días")
            except ErrorTelegram as e:
                if e.codigo == 409:
                    log("ERROR: otro programa está leyendo los mensajes con este mismo token (conflicto 409). Revisa que no haya dos "
                        "receptores con el mismo bot, por ejemplo producción y QA.")
                elif e.codigo == 401:
                    log("ERROR: Telegram rechazó el token (401). Revisa TG_TOKEN.")
                else:
                    log(f"ERROR de Telegram: {e}")
                self.dormir(e.reintentar_en or min(espera, 60)); espera = min(espera * 2, 60)
            except (urllib.error.URLError, OSError, TimeoutError) as e:
                log(f"AVISO: sin conexión con Telegram ({type(e).__name__}: {e}); reintento en {espera} s")
                self.dormir(espera); espera = min(espera * 2, 60)


def desde_entorno(entorno=os.environ):
    token = entorno.get("TG_TOKEN", "")
    if not token:
        raise SystemExit("Falta TG_TOKEN (el token del bot de este ambiente).")
    carpeta = os.path.join(entorno.get("DB_DIR", "/datos"), "telegram")
    api = TelegramAPI(token, entorno.get("TG_API_URL", "https://api.telegram.org"))
    return Receptor(api, AL.Almacen(carpeta), leer_chats(entorno.get("TG_CHATS", "")), TU.zona(entorno.get("TZ", "America/Mexico_City"))), \
        int(entorno.get("TG_CONSERVAR_DIAS", "30"))


def salud(entorno=os.environ, maximo=180):
    ruta = os.path.join(entorno.get("DB_DIR", "/datos"), "telegram", "vivo")
    try:
        return time.time() - os.path.getmtime(ruta) < maximo
    except OSError:
        return False
