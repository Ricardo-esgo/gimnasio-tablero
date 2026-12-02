"""Crea <datos>/resolv.conf SOLO si no existe (SERVICIO=dns; lo corre un contenedor de un solo uso antes del receptor y la lectura).

Para qué: en algunos servidores (NAS) el DNS que Docker reparte a los contenedores no se puede leer o no llega a Internet, y el receptor de
Telegram y la lectura con Claude no encuentran a Telegram ni a Anthropic. El compose monta este archivo como /etc/resolv.conf de esos dos
servicios. Docker no sabe crear un archivo que falta (crea una CARPETA con ese nombre y el contenedor no arranca); por eso lo crea este paso.

Reglas:
  - Si el archivo ya existe NO se toca: es el de cada instalación y se puede editar a mano.
  - Si en su lugar hay una carpeta VACÍA con ese nombre (la que crea Docker cuando el archivo falta), se quita y se crea el archivo.
  - Si no se puede dejar un archivo válido termina con código 1 y un mensaje claro (así el compose no sigue con un DNS roto).
"""
import os
import sys

import config as CF

NOMBRE = "resolv.conf"
CONTENIDO = """\
# Creado por el tablero la primera vez que no existía. Es el DNS de los contenedores del receptor de Telegram y de la lectura con Claude.
# Se puede editar a mano; mientras el archivo exista, el tablero no lo vuelve a crear ni lo cambia. Tras editarlo: docker compose restart
# 127.0.0.11 es el DNS de Docker: resuelve los nombres de los contenedores (por ejemplo «tablero») y consulta el DNS del servidor.
nameserver 127.0.0.11
# Respaldo, por si el DNS del servidor (p. ej. Tailscale) no llega a Internet:
nameserver 1.1.1.1
nameserver 8.8.8.8
"""


def preparar(db_dir, log=print):
    """Devuelve «creado», «existe» o «reparado»; lanza OSError con el motivo si no se pudo."""
    ruta = os.path.join(db_dir, NOMBRE)
    reparado = False
    if os.path.isdir(ruta) and not os.path.islink(ruta):
        try:
            os.rmdir(ruta)                                     # solo si está vacía: es la que crea Docker, no datos de nadie
        except OSError as e:
            raise OSError(f"«{ruta}» es una carpeta y no está vacía; bórrala o renómbrala y vuelve a levantar el compose ({e.strerror}).")
        reparado = True
    elif os.path.lexists(ruta):
        return "existe"
    tmp = ruta + ".nuevo"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(CONTENIDO)
        os.chmod(tmp, 0o644)                                   # legible por cualquier usuario del contenedor
        os.replace(tmp, ruta)
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise OSError(f"no pude crear «{ruta}» ({e.strerror}). La carpeta de datos debe poder escribirla el usuario PUID:PGID del compose.")
    return "reparado" if reparado else "creado"


def principal(entorno=os.environ, log=print):
    db_dir = CF.texto("DB_DIR", "/datos", entorno)
    try:
        estado = preparar(db_dir, log)
    except OSError as e:
        log(f"DNS: {e}")
        return 1
    ruta = os.path.join(db_dir, NOMBRE)
    log({"creado": f"DNS: creé {ruta} con los valores por omisión (puedes editarlo).",
         "reparado": f"DNS: había una carpeta vacía llamada {ruta}; la cambié por el archivo con los valores por omisión.",
         "existe": f"DNS: {ruta} ya existe; no lo toco."}[estado])
    return 0


if __name__ == "__main__":
    sys.exit(principal())
