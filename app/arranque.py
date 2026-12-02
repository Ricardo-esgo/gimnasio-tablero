"""Lanzador de la imagen: arranca lo que dice la variable SERVICIO (es el CMD de la imagen; un `command:` del compose lo sustituye).

  SERVICIO=tablero   python servidor.py                  el tablero y su API                (valor por omisión de la imagen normal)
  SERVICIO=telegram  python -m lector_tg                 el receptor de Telegram
  SERVICIO=ia        python -m lector_ia --vivo          la lectura con Claude              (valor por omisión de la imagen -ia)
  SERVICIO=dns       python dns_inicial.py               paso de un solo uso: crea <datos>/resolv.conf si falta (ver dns_inicial.py)

Antes de arrancar fija dos valores por omisión que el proceso necesita desde el principio: TZ (America/Mexico_City) y, para «ia», HOME
(DB_DIR/lector_ia/home: ahí guarda su configuración Claude Code) cuando el HOME del contenedor no se puede escribir.
"""
import os
import sys

import config as CF

SERVICIOS = {
    "tablero": ["python", "servidor.py"],
    "telegram": ["python", "-m", "lector_tg"],
    "ia": ["python", "-m", "lector_ia", "--vivo"],
    "dns": ["python", "dns_inicial.py"],
}


def servicio(entorno=os.environ):
    nombre = CF.texto("SERVICIO", "tablero", entorno).lower()
    if nombre not in SERVICIOS:
        raise SystemExit(f"SERVICIO=«{nombre}» no es válido. Los valores posibles son: {', '.join(SERVICIOS)}.")
    return nombre


def preparar(nombre, entorno=os.environ):
    if not CF.texto("TZ", "", entorno):
        entorno["TZ"] = "America/Mexico_City"
    if nombre == "ia":
        home = CF.texto("HOME", "", entorno)
        if not home or not os.access(home, os.W_OK):
            destino = os.path.join(CF.texto("DB_DIR", "/datos", entorno), "lector_ia", "home")
            try:
                os.makedirs(destino, exist_ok=True)
                entorno["HOME"] = destino
            except OSError:
                pass                                           # sin carpeta de datos escribible, la propia lectura avisará con su mensaje


def principal(entorno=os.environ, ejecutar=os.execvp):
    nombre = servicio(entorno)
    preparar(nombre, entorno)
    orden = SERVICIOS[nombre]
    sys.stdout.flush()
    ejecutar(orden[0], orden)


if __name__ == "__main__":
    principal()
