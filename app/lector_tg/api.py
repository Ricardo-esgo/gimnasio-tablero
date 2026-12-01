"""Cliente mínimo de la API de bots de Telegram (solo biblioteca estándar)."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

LIMITE_ARCHIVO = 20 * 1024 * 1024          # un bot no puede descargar archivos de más de 20 MB


class ErrorTelegram(Exception):
    def __init__(self, codigo, descripcion, reintentar_en=None):
        super().__init__(f"Telegram {codigo}: {descripcion}")
        self.codigo = codigo
        self.descripcion = descripcion
        self.reintentar_en = reintentar_en


def _utf16(texto):
    """Longitud en unidades UTF-16, que es como Telegram cuenta los desplazamientos de las menciones."""
    return len(texto.encode("utf-16-le")) // 2


class TelegramAPI:
    def __init__(self, token, url_base="https://api.telegram.org", tiempo_espera=40):
        self.token = token
        self.url_base = url_base.rstrip("/")
        self.tiempo_espera = tiempo_espera

    def _llamar(self, metodo, datos=None, espera=None):
        url = f"{self.url_base}/bot{self.token}/{metodo}"
        cuerpo = json.dumps(datos or {}).encode()
        req = urllib.request.Request(url, cuerpo, {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=espera or self.tiempo_espera) as r:
                resp = json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                resp = json.loads(e.read())
            except Exception:
                raise ErrorTelegram(e.code, e.reason)
        if not resp.get("ok"):
            params = resp.get("parameters") or {}
            raise ErrorTelegram(resp.get("error_code", 0), resp.get("description", ""), params.get("retry_after"))
        return resp["result"]

    def quien_soy(self):
        return self._llamar("getMe")

    def actualizaciones(self, desde, espera_larga=30):
        return self._llamar("getUpdates", {"offset": desde, "timeout": espera_larga,
                                           "allowed_updates": ["message", "edited_message", "callback_query"]},
                            espera=espera_larga + 15)

    def archivo(self, file_id):
        """Descarga un archivo y devuelve sus bytes (None si pesa más del límite)."""
        info = self._llamar("getFile", {"file_id": file_id})
        if info.get("file_size", 0) > LIMITE_ARCHIVO:
            return None
        url = f"{self.url_base}/file/bot{self.token}/{urllib.parse.quote(info['file_path'])}"
        with urllib.request.urlopen(url, timeout=60) as r:
            return r.read()

    def enviar(self, chat_id, texto, responder_a=None, mencionar=None, botones=None):
        """Escribe en un chat. `mencionar` = (user_id, nombre): el texto empieza con ese nombre enlazado a la persona.
        `botones` = filas de [etiqueta, dato]: botones que salen bajo el mensaje (el dato mide como máximo 64 bytes)."""
        datos = {"chat_id": chat_id, "text": texto}
        if responder_a:
            datos["reply_parameters"] = {"message_id": responder_a, "allow_sending_without_reply": True}
        if mencionar:
            uid, nombre = mencionar
            datos["text"] = f"{nombre}, {texto}"
            datos["entities"] = [{"type": "text_mention", "offset": 0, "length": _utf16(nombre), "user": {"id": uid}}]
        if botones:
            datos["reply_markup"] = {"inline_keyboard": [[{"text": etiqueta, "callback_data": dato} for etiqueta, dato in fila] for fila in botones]}
        return self._llamar("sendMessage", datos)

    def responder_boton(self, callback_id, texto=None):
        """Quita el «cargando» del botón que se pulsó (y, si se da, muestra un aviso breve arriba)."""
        datos = {"callback_query_id": callback_id}
        if texto:
            datos["text"] = texto[:190]
        return self._llamar("answerCallbackQuery", datos)

    def editar(self, chat_id, message_id, texto, entities=None):
        """Cambia el texto de un mensaje del bot y le quita los botones."""
        datos = {"chat_id": chat_id, "message_id": message_id, "text": texto, "reply_markup": {"inline_keyboard": []}}
        if entities:
            datos["entities"] = entities
        return self._llamar("editMessageText", datos)
