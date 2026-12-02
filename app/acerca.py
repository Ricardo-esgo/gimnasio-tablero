"""Datos de la pantalla «Acerca de» (engrane, solo admin): versión, fechas, horas en línea, descripción de la arquitectura y el manual.

╔══════════════════════════════════════════════════════════════════════════════════════════════════════════════════╗
║  REGLA DE TRABAJO: cada vez que se genera un paquete, se actualiza PAQUETE_FECHA con la fecha y hora en que se   ║
║  genera (hora de Ciudad de México, con su desfase). Esta pantalla es la que muestra «Fecha del paquete».          ║
║  Si se cambia la arquitectura (un servicio nuevo, un tercero nuevo), también se editan DESCRIPCION y el SVG.      ║
╚══════════════════════════════════════════════════════════════════════════════════════════════════════════════════╝
"""
import datetime
import os
import sys
import time

import logs as LG

PAQUETE_FECHA = "2026-12-02T14:48:00-06:00"        # ← ACTUALIZAR en cada paquete (se re-estampa al generarlo)
LEYENDA = "Ricardo españa powered by Claude pro"
MANUAL = "manual.pdf"                              # siempre con este nombre y siempre en la carpeta de datos (DB_DIR); no se configura
DIAGRAMA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "acerca_arquitectura.svg")

DESCRIPCION = (
    "El sistema corre en un NAS con Docker Compose como tres contenedores que comparten la carpeta /datos. El Tablero es una aplicación "
    "Python que sirve esta pantalla y la API, guarda todo en una base SQLite, genera sola la nómina, los bonos y los gastos recurrentes y "
    "hace los respaldos. El Receptor de Telegram escucha los grupos del gimnasio a través del bot, guarda mensajes y fotos y envía los avisos; "
    "la Lectura con Claude toma esos reportes, los lee con Claude (las notas de voz las transcribe Whisper dentro del mismo contenedor), "
    "hace las cuentas y los registra en el Tablero por su API, preguntando al autor cuando algo no cuadra. Telegram y Claude son servicios de "
    "terceros: si alguno falla, el tablero y lo ya registrado siguen funcionando y la captura se reanuda sola cuando regresan. Un monitor "
    "externo (Uptime Kuma) recibe el «sigo vivo» de cada contenedor y las imágenes se publican desde GitHub."
)


def _fecha(iso):
    """Texto legible de un ISO 8601 (o None). La pantalla lo muestra en hora de Ciudad de México."""
    try:
        return datetime.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).isoformat()
    except (TypeError, ValueError):
        return None


def paquete_valido(valor=PAQUETE_FECHA):
    """True si PAQUETE_FECHA es una fecha y hora completas con su desfase (así nunca se publica «sin fecha» o con un formato roto)."""
    try:
        d = datetime.datetime.fromisoformat(valor)
    except (TypeError, ValueError):
        return False
    return d.tzinfo is not None


def manual(db_dir):
    ruta = os.path.join(db_dir, MANUAL)
    try:
        st = os.stat(ruta)
    except OSError:
        return {"existe": False, "nombre": MANUAL}
    if not os.path.isfile(ruta):
        return {"existe": False, "nombre": MANUAL}
    return {"existe": True, "nombre": MANUAL, "tamano": st.st_size, "modificado": datetime.datetime.fromtimestamp(st.st_mtime).astimezone().isoformat()}


def diagrama():
    try:
        with open(DIAGRAMA, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def datos(db_dir, version, fecha_imagen, ambiente, esquema, inicio_tablero, ahora=None, entorno=None):
    """Lo que entrega /api/admin/acerca. Las horas en línea son desde el último arranque de cada contenedor."""
    ahora = time.time() if ahora is None else ahora
    en_linea = []
    for s in LG.SERVICIOS:
        ini = LG.inicio(s, entorno or {"DB_DIR": db_dir}) or (inicio_tablero if s == "tablero" else None)
        en_linea.append({"id": s, "nombre": LG.NOMBRES[s], "desde": datetime.datetime.fromtimestamp(ini).astimezone().isoformat() if ini else None,
                         "horas": round(max(0, ahora - ini) / 3600, 1) if ini else None})
    return {"version": version or "", "publicacion": _fecha(fecha_imagen), "paquete": _fecha(PAQUETE_FECHA), "ambiente": ambiente, "esquema": esquema,
            "python": sys.version.split()[0], "zona": time.strftime("%Z"), "en_linea": en_linea, "descripcion": DESCRIPCION, "diagrama": diagrama(),
            "leyenda": LEYENDA, "manual": manual(db_dir)}
