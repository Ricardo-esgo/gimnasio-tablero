"""Qué es cada imagen que llega al chat de cierres, apenas llega.

Claude mira la imagen enseguida (sin esperar el minuto que se da a un cierre para terminar de llegar completo) y dice si es:
  cierre  parte de un cierre de caja (pantalla del sistema, hoja de la libreta, comprobante de transferencia o voucher de terminal)
  gasto   un ticket o nota de compra: ese tema es del chat de operaciones; aquí se ignora
  otra    cualquier otra cosa (una selfie, un meme, una captura de otro tema): se ignora

Solo las que son de un cierre siguen su camino (el reporte se atiende cuando pasa un minuto desde que llegó la última imagen). Ante la duda se deja
pasar como cierre: es peor perder la foto de un cierre que leer una imagen de más. Si Claude no responde tras unos intentos, también pasa.
En el chat de operaciones no se clasifica aparte: ahí la lectura del ticket (gastos.py) ya dice si la imagen es un gasto o no.
"""
import concurrent.futures
import datetime
import os

from lector_tg import almacen as AL

from .ejecutor import ErrorLectura

CLASES = ("cierre", "gasto", "otra")
INTENTOS = 3
ESPERA_MAX_SEG = 300               # una imagen sin clasificar no detiene a su reporte más de esto (Claude caído: pasa como cierre)
DIAS_ATRAS = 3

PROMPT = """Eres el clasificador de imágenes de un gimnasio. Mira UNA imagen que alguien mandó al chat de cierres de caja y di de qué trata.

- "cierre": parte del cierre de caja de un turno: la pantalla del sistema de ventas o caja, la hoja o libreta escrita a mano con las ventas del día, o el
  comprobante de un pago recibido (captura de una transferencia SPEI, voucher de la terminal de tarjetas).
- "gasto": un ticket, nota, factura o comprobante de una COMPRA o un pago que hizo el gimnasio (tienda, proveedor, servicio, renta).
- "otra": cualquier otra cosa (personas, comida, memes, capturas de otros temas, documentos que nada tienen que ver).

Responde SOLO con este JSON: {"tipo": "cierre|gasto|otra", "seguridad": "alta|media|baja"}
Pon "baja" si de verdad no se puede saber."""


def validar(crudo):
    """Lo que dijo Claude -> "cierre" | "gasto" | "otra". Un formato raro o poca seguridad cuentan como «cierre» (que pase)."""
    crudo = crudo if isinstance(crudo, dict) else {}
    tipo = str(crudo.get("tipo") or "").strip().lower()
    if tipo not in CLASES:
        return "cierre"
    if tipo != "cierre" and str(crudo.get("seguridad") or "").strip().lower() == "baja":
        return "cierre"
    return tipo


class Imagenes:
    def __init__(self, vivo, ejecutor, paralelo=3, intentos=INTENTOS):
        self.v, self.al, self.ejecutor, self.intentos = vivo, vivo.al, ejecutor, intentos
        self.activa = ejecutor is not None and hasattr(ejecutor, "preguntar")
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=paralelo, thread_name_prefix="clasifica") if self.activa else None
        self._vuelo = {}                                      # (chat, mensaje) -> futuro
        self._fallos = {}

    def _chat_de_cierres(self, chat_id):
        return "cierre" in (self.v.chats.get(chat_id) or {}).get("tipos", ())

    def pendiente(self, m, ahora):
        """True si es la foto de un reporte de cierres que todavía no se clasifica (y no lleva tanto esperando que ya se deje pasar)."""
        if not self.activa or m["adjunto"] != "photo" or m["clase"] is not None or not self._chat_de_cierres(m["chat_id"]):
            return False
        if (m["foto_error"] or "").startswith(("grande", "purgada")):
            return False
        return m["recibido_utc"] > AL.iso(ahora - datetime.timedelta(seconds=ESPERA_MAX_SEG))

    def _preguntar(self, ruta):
        return self.ejecutor.preguntar(PROMPT, [(os.path.basename(ruta), ruta)])

    def ciclo(self, ahora):
        """Manda a clasificar las imágenes nuevas (varias a la vez) y aplica lo que ya se resolvió. No espera a Claude: regresa enseguida."""
        if not self.activa:
            return
        for clave, f in list(self._vuelo.items()):
            if not f.done():
                continue
            del self._vuelo[clave]
            m = self.al.mensaje(*clave)
            if m is None or m["clase"] is not None:
                continue
            try:
                clase = validar(f.result())
            except Exception as e:                            # ErrorLectura u otro: se reintenta; a la tercera pasa como cierre
                self._fallos[clave] = self._fallos.get(clave, 0) + 1
                self.v_log(f"Imagen #{clave[1]}: no se pudo clasificar ({type(e).__name__}: {e}); intento {self._fallos[clave]} de {self.intentos}.")
                if self._fallos[clave] < self.intentos:
                    continue
                clase = "cierre"
            self._aplicar(m, clase)
        desde = AL.iso(ahora - datetime.timedelta(days=DIAS_ATRAS))
        for m in self.al.con.execute("SELECT * FROM mensajes WHERE adjunto='photo' AND procesado=0 AND clase IS NULL AND foto IS NOT NULL AND enviado_utc>=? "
                                     "ORDER BY enviado_utc, message_id LIMIT 30", (desde,)).fetchall():
            clave = (m["chat_id"], m["message_id"])
            if clave in self._vuelo or not self._chat_de_cierres(m["chat_id"]) or (m["foto_error"] or "").startswith(("grande", "purgada")):
                continue
            self._vuelo[clave] = self._pool.submit(self._preguntar, self.al.ruta_foto(m["foto"]))

    def _aplicar(self, m, clase):
        self.al.guardar_clase(m["chat_id"], m["message_id"], clase)
        if clase == "cierre":
            self.v_log(f"Imagen #{m['message_id']} de {m['usuario'] or '?'}: es de un cierre.")
            return
        self.al.marcar_procesados([m])
        self.v_log(f"Imagen #{m['message_id']} de {m['usuario'] or '?'} en el chat de cierres: es {'un gasto' if clase == 'gasto' else 'otro tema'}; se ignora.")

    def v_log(self, msg):
        from .vivo import log
        log(msg)
