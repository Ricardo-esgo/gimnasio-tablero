"""Revisión de salud de la imagen (la usa el HEALTHCHECK del Dockerfile): termina con 0 si el servicio que corre en este contenedor está sano.

  SERVICIO=tablero   responde /salud en su propio puerto
  SERVICIO=telegram  el receptor dio señales de vida en los últimos 3 min
  SERVICIO=ia        la lectura dio señales de vida en los últimos 15 min
"""
import os
import sys
import urllib.request

import config as CF


def revisar(entorno=os.environ):
    servicio = CF.texto("SERVICIO", "tablero", entorno).lower()
    if servicio == "tablero":
        puerto = CF.texto("PORT", "8080", entorno)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{puerto}/salud", timeout=5) as r:
                return r.status == 200
        except Exception:
            return False
    if servicio == "telegram":
        from lector_tg import receptor
        return receptor.salud(entorno)
    if servicio == "ia":
        from lector_ia import vivo
        return vivo.salud(entorno)
    return False


if __name__ == "__main__":
    sys.exit(0 if revisar() else 1)
