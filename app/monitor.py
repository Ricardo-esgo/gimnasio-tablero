"""Aviso periódico de «sigo vivo» a un monitor externo (por ejemplo un monitor de tipo *push* de Uptime Kuma).

Cada contenedor (tablero, receptor de Telegram, lector con Claude) puede avisar por sí solo, sin abrir ningún puerto:

  MONITOR_PUSH_URL   la dirección que da el monitor (con su clave). Vacía = no se avisa. Solo vive en el .env; nunca se escribe en el log.
  MONITOR_PUSH_SEG   cada cuántos segundos se avisa (por omisión 60; mínimo 10). En el monitor, el plazo debe ser mayor (por ejemplo 150 s).

Solo se avisa mientras la revisión de salud del propio contenedor sale bien. Si falla o el proceso muere, los avisos se detienen y el monitor
da la alarma al vencer su plazo. Si el monitor no responde no pasa nada: se anota una vez en el log y se sigue intentando.
"""
import threading
import time
import urllib.parse
import urllib.request

MINIMO_SEG = 10


def _destino(url):
    """Solo el servidor, para el log: la dirección completa lleva la clave del monitor."""
    return urllib.parse.urlsplit(url).netloc or "?"


def avisar(url, abrir=urllib.request.urlopen, espera=10):
    """Un aviso. True si el monitor lo recibió."""
    with abrir(url, timeout=espera) as r:
        return 200 <= getattr(r, "status", 200) < 300


def latir(url, salud, estado, log=print, abrir=urllib.request.urlopen):
    """Una vuelta: revisa la salud y, si está bien, avisa. `estado` (dict) recuerda qué se anotó en el log para no repetirlo cada minuto."""
    try:
        sano = bool(salud())
    except Exception as e:
        if estado.get("sano", True):
            log(f"Monitor: la revisión de salud falló ({type(e).__name__}); no se avisa.")
        estado["sano"] = False
        return False
    if not sano:
        if estado.get("sano", True):
            log("Monitor: este servicio no está sano; se dejan de mandar avisos.")
        estado["sano"] = False
        return False
    if not estado.get("sano", True):
        log("Monitor: este servicio volvió a estar sano; se reanudan los avisos.")
    estado["sano"] = True
    try:
        ok = avisar(url, abrir)
    except Exception as e:
        ok, motivo = False, f"{type(e).__name__}: {e}"
    else:
        motivo = "respondió con error"
    if ok:
        if estado.get("enlace") is False:
            log(f"Monitor: {_destino(url)} volvió a responder.")
        estado["enlace"] = True
        return True
    if estado.get("enlace", True):
        log(f"AVISO: el monitor {_destino(url)} no recibió el aviso ({motivo}); se sigue intentando.")
    estado["enlace"] = False
    return False


def iniciar(entorno, salud, log=print, abrir=urllib.request.urlopen, dormir=time.sleep, parar=lambda: False):
    """Arranca el hilo de avisos si hay MONITOR_PUSH_URL. Devuelve el hilo (o None si no hay nada que avisar)."""
    url = (entorno.get("MONITOR_PUSH_URL") or "").strip()
    if not url:
        return None
    if not url.startswith(("http://", "https://")):
        log("AVISO: MONITOR_PUSH_URL no empieza con http:// ni https://; no se mandarán avisos al monitor.")
        return None
    try:
        cada = max(MINIMO_SEG, float(entorno.get("MONITOR_PUSH_SEG") or 60))
    except ValueError:
        cada = 60.0
    estado = {}

    def hilo():
        while not parar():
            latir(url, salud, estado, log, abrir)
            dormir(cada)

    t = threading.Thread(target=hilo, daemon=True, name="monitor")
    t.start()
    log(f"Monitor: se avisa a {_destino(url)} cada {cada:g} s mientras este servicio esté sano.")
    return t
