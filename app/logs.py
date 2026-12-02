"""Log en archivo, además de la salida estándar de Docker: lo escriben los tres servicios (tablero, receptor de Telegram, lectura con Claude) en
la carpeta compartida DB_DIR/logs, y la pantalla «Salud del sistema» (solo admin) lo lee desde el tablero.

  DB_DIR/logs/<servicio>-AAAA-MM-DD.log   un archivo por día y por servicio (tablero | telegram | ia)
  DB_DIR/logs/<servicio>.inicio           cuándo arrancó el servicio (para las «horas en línea» de Acerca de)

Variables (todas opcionales):
  LOGS_ARCHIVO   "true" (por omisión) o "false": apaga el archivo y las marcas de inicio (el log sigue saliendo por `docker logs`).
  LOG_DIAS       cuántos días se conservan los archivos (por omisión 14); los más viejos se borran solos.
  LOG_MAX_MB     tope de cada archivo diario (por omisión 8 MB); al llegar se anota una vez y ese día ya no se escribe más.

Nunca se rompe el servicio por culpa del log: cualquier error de disco se ignora. Antes de escribir se tapan los datos secretos que pudieran
colarse (token del bot de Telegram, claves de Claude, «Bearer …»); el log de Docker es el mismo texto de siempre.
"""
import glob
import os
import re
import threading
import time

import config as CF

SERVICIOS = ("tablero", "telegram", "ia")
NOMBRES = {"tablero": "Tablero", "telegram": "Receptor de Telegram", "ia": "Lectura con Claude"}
_MARCA = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s?(.*)$", re.S)
_ERROR_MAYUS = re.compile(r"\bERROR\b|Traceback|CRÍTICO|error interno")
_AVISO = re.compile(r"\b(AVISO|ALERTA)\b|login fallido|\bfall[óo]\b|no se pudo|sin conexión")
_SECRETOS = (
    (re.compile(r"bot\d{6,}:[A-Za-z0-9_-]{20,}"), "bot***"),
    (re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b"), "***:***"),
    (re.compile(r"sk-ant-[A-Za-z0-9_-]{10,}"), "sk-ant-***"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._~+/=-]{8,}"), "Bearer ***"),
    (re.compile(r"(?i)(token|clave|secret|password|contraseña)(\s*[=:]\s*)[^\s,;\"']{8,}"), r"\1\2***"),
)
_candado = threading.Lock()
_estado = {"dia": None, "ruta": None, "tam": 0, "lleno": False, "fallo_hasta": 0.0, "limpiado": None}


def tapar(texto):
    """Quita del texto lo que parezca una clave. Es defensa extra: el código ya evita escribirlas."""
    for patron, reemplazo in _SECRETOS:
        texto = patron.sub(reemplazo, texto)
    return texto


def carpeta(entorno=None):
    return os.path.join(CF.texto("DB_DIR", "/datos", entorno), "logs")


def nivel(linea):
    """«error», «aviso» o «info», según lo que dice la línea (el log no lleva un nivel aparte)."""
    if _ERROR_MAYUS.search(linea):
        return "error"
    if _AVISO.search(linea):
        return "aviso"
    return "info"


def anotar(servicio, linea, entorno=None, ahora=None):
    """Agrega la línea (que ya lleva su fecha y hora) al archivo de hoy. Devuelve True si se escribió. Nunca lanza errores."""
    try:
        if servicio not in SERVICIOS or not CF.si("LOGS_ARCHIVO", True, entorno):
            return False
        t = ahora if ahora is not None else time.time()
        with _candado:
            if t < _estado["fallo_hasta"]:
                return False
            dia = time.strftime("%Y-%m-%d", time.localtime(t))
            raiz = carpeta(entorno)
            ruta = os.path.join(raiz, f"{servicio}-{dia}.log")
            if _estado["ruta"] != ruta:
                os.makedirs(raiz, exist_ok=True)
                _estado.update(ruta=ruta, dia=dia, tam=os.path.getsize(ruta) if os.path.exists(ruta) else 0, lleno=False)
                _limpiar(raiz, entorno, t)
            if _estado["lleno"]:
                return False
            texto = tapar(str(linea)).rstrip("\n").replace("\n", "\n  ") + "\n"
            tope = int(CF.numero("LOG_MAX_MB", 8.0, entorno) * 1024 * 1024)
            if _estado["tam"] + len(texto.encode()) > tope:
                texto = f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t))} AVISO: el archivo de log de hoy llegó a su tope ({tope // 1048576} MB); lo que sigue solo está en `docker logs`.\n"
                _estado["lleno"] = True
            with open(ruta, "a", encoding="utf-8") as f:
                f.write(texto)
            _estado["tam"] += len(texto.encode())
        return True
    except Exception:
        _estado["fallo_hasta"] = (ahora if ahora is not None else time.time()) + 60       # si el disco falla, no insistir en cada línea
        _estado["ruta"] = None
        return False


def _limpiar(raiz, entorno, t):
    """Borra los archivos de log con más de LOG_DIAS días (una vez por día y por proceso)."""
    dias = CF.numero("LOG_DIAS", 14.0, entorno)
    corte = t - dias * 86400
    for ruta in glob.glob(os.path.join(raiz, "*-????-??-??.log")):
        try:
            if os.path.getmtime(ruta) < corte:
                os.remove(ruta)
        except OSError:
            pass


def marcar_inicio(servicio, entorno=None, ahora=None):
    """Anota cuándo arrancó el servicio; la pantalla Acerca de calcula con esto las horas en línea."""
    try:
        if servicio not in SERVICIOS or not CF.si("LOGS_ARCHIVO", True, entorno):
            return False
        raiz = carpeta(entorno)
        os.makedirs(raiz, exist_ok=True)
        with open(os.path.join(raiz, f"{servicio}.inicio"), "w") as f:
            f.write(str(int(ahora if ahora is not None else time.time())))
        return True
    except Exception:
        return False


def inicio(servicio, entorno=None):
    """Segundo (desde 1970) en que arrancó el servicio, o None si no hay marca."""
    try:
        with open(os.path.join(carpeta(entorno), f"{servicio}.inicio")) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def archivos(servicio, entorno=None):
    """Archivos de log del servicio, del más viejo al más nuevo."""
    return sorted(glob.glob(os.path.join(carpeta(entorno), f"{servicio}-????-??-??.log")))


def _ultimas(ruta, maximo_bytes):
    """Texto de las últimas líneas de un archivo (como mucho `maximo_bytes`), sin cortar la primera línea a la mitad."""
    with open(ruta, "rb") as f:
        f.seek(0, os.SEEK_END)
        tam = f.tell()
        f.seek(max(0, tam - maximo_bytes))
        datos = f.read()
    texto = datos.decode("utf-8", "replace")
    if tam > maximo_bytes:
        texto = texto.split("\n", 1)[-1]
    return texto


def leer(servicios=SERVICIOS, filtro="todo", buscar="", cuantas=200, entorno=None, maximo_bytes=1_500_000):
    """Las últimas `cuantas` líneas (más nuevas al final) de los servicios pedidos, mezcladas por hora.
    filtro: «todo», «aviso» (avisos y errores) o «error». Una línea que continúa a la anterior se agrupa con ella.
    -> {"lineas": [{"hora", "servicio", "nivel", "texto"}], "archivos": n, "recortado": bool}"""
    cuantas = max(1, min(int(cuantas), 1000))
    buscar = (buscar or "").strip().lower()
    junto, n_archivos = [], 0
    for s in servicios:
        if s not in SERVICIOS:
            continue
        pendiente = maximo_bytes
        trozos = []
        for ruta in reversed(archivos(s, entorno)):
            if pendiente <= 0:
                break
            try:
                texto = _ultimas(ruta, pendiente)
            except OSError:
                continue
            n_archivos += 1
            trozos.append(texto)
            pendiente -= len(texto.encode())
        orden = 0
        actual = None
        for texto in reversed(trozos):                                     # del más viejo al más nuevo
            for crudo in texto.split("\n"):
                if not crudo.strip():
                    continue
                m = _MARCA.match(crudo)
                if m:
                    actual = {"hora": m.group(1), "servicio": s, "texto": m.group(2), "_o": orden}
                    junto.append(actual)
                    orden += 1
                elif actual is not None:
                    actual["texto"] += "\n" + crudo.strip()
    for x in junto:
        x["nivel"] = nivel(x["texto"])
    rango = {"todo": 0, "aviso": 1, "error": 2}.get(filtro, 0)
    peso = {"info": 0, "aviso": 1, "error": 2}
    junto = [x for x in junto if peso[x["nivel"]] >= rango and (not buscar or buscar in x["texto"].lower() or buscar in x["servicio"])]
    junto.sort(key=lambda x: (x["hora"], x["servicio"], x["_o"]))
    recortado = len(junto) > cuantas
    for x in junto:
        x.pop("_o", None)
    return {"lineas": junto[-cuantas:], "archivos": n_archivos, "recortado": recortado}


def espacio(entorno=None):
    """Bytes que ocupan hoy los archivos de log."""
    total = 0
    for ruta in glob.glob(os.path.join(carpeta(entorno), "*.log")):
        try:
            total += os.path.getsize(ruta)
        except OSError:
            pass
    return total

