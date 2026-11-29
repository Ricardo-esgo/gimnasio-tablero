"""Reconstruye, a partir de una exportación de chat de WhatsApp, los mensajes como si hubieran llegado por Telegram.

Sirve para probar el módulo que sigue (lectura con Claude y registro en el tablero) con datos reales sin esperar mensajes nuevos.
Deja una carpeta con la MISMA estructura que usa el receptor (telegram/mensajes.db y telegram/fotos/...), así que lo que lea de ahí no
distingue si vino de Telegram o de WhatsApp.

    python -m lector_tg.importar_whatsapp chat.txt CARPETA_DE_FOTOS DESTINO [--chat-id -1001] [--grupo cierres]

Después: DB_DIR=DESTINO TG_CHATS="-1001=cierres:cierre,gasto,pago" python -m lector_tg --grupos 50

Límites: WhatsApp guarda la hora solo hasta el minuto (los segundos se reparten en el orden del archivo); no hay álbumes (las fotos
seguidas del mismo autor en el mismo minuto se agrupan como álbum, que es lo que haría Telegram), ni respuestas, ni ediciones.
"""
import argparse
import datetime
import hashlib
import os
import re
import shutil
import sys

from . import almacen as AL
from . import turnos as TU

ENCABEZADO = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{4}),? (\d{1,2}):(\d{2})\s*(?:([ap])\.?\s*m\.?)?\s+-\s+([^:]+?):\s?(.*)$", re.I)
ADJUNTO = re.compile(r"^‎?\s*(\S+\.(\w{2,5}))\s+\((?:archivo adjunto|file attached)\)\s*$", re.I)
TIPOS = {"jpg": "photo", "jpeg": "photo", "png": "photo", "webp": "photo", "opus": "voice", "ogg": "voice", "m4a": "voice", "mp3": "audio",
         "mp4": "video", "pdf": "document"}


def _limpiar(linea):
    return linea.replace(" ", " ").replace("\xa0", " ").rstrip("\r")


def leer_chat(texto):
    """Líneas de la exportación -> [{local: datetime sin zona, autor, texto, archivo}] en el orden del archivo."""
    mensajes = []
    for linea in texto.split("\n"):
        m = ENCABEZADO.match(_limpiar(linea))
        if m:
            d, mo, y, h, mi, ap, autor, resto = m.groups()
            h = int(h)
            if ap:
                h = h % 12 + (12 if ap.lower() == "p" else 0)
            mensajes.append({"local": datetime.datetime(int(y), int(mo), int(d), h, int(mi)), "autor": autor.strip(), "texto": resto, "archivo": None})
        elif mensajes:
            mensajes[-1]["texto"] += "\n" + _limpiar(linea)      # el pie de una foto o un mensaje de varias líneas
    for m in mensajes:
        lineas = m["texto"].split("\n")
        a = ADJUNTO.match(lineas[0])
        if a:
            m["archivo"] = a.group(1)
            m["texto"] = "\n".join(lineas[1:]).strip()
        else:
            m["texto"] = m["texto"].strip("‎ \n")
    return mensajes


def importar(archivo_chat, carpeta_fotos, destino, chat_id=-1001, grupo="cierres", zona="America/Mexico_City", copiar=True):
    z = TU.zona(zona)
    with open(archivo_chat, encoding="utf-8") as f:
        mensajes = leer_chat(f.read())
    al = AL.Almacen(os.path.join(destino, "telegram"))
    por_minuto, previo, album, faltan, nuevos = {}, None, 0, [], 0
    for n, m in enumerate(mensajes, 1):
        minuto = m["local"]
        seg = por_minuto[minuto] = por_minuto.get(minuto, -1) + 1             # el orden del archivo dentro del mismo minuto
        enviado = (minuto + datetime.timedelta(seconds=min(seg, 59))).replace(tzinfo=z)
        tipo = TIPOS.get(m["archivo"].rsplit(".", 1)[-1].lower(), "document") if m["archivo"] else None
        foto, error = None, None
        if m["archivo"] and tipo == "photo":
            origen = os.path.join(carpeta_fotos, m["archivo"])
            if os.path.exists(origen):
                rel = os.path.join("fotos", str(chat_id), f"{n}_{m['archivo']}")
                os.makedirs(os.path.dirname(al.ruta_foto(rel)), exist_ok=True)
                if copiar:
                    shutil.copyfile(origen, al.ruta_foto(rel))
                foto = rel
            else:
                error, faltan = "FileNotFoundError: la exportación no trae el archivo", faltan + [m["archivo"]]
        # fotos seguidas del mismo autor en el mismo minuto = un álbum (como las agruparía Telegram)
        if tipo == "photo" and previo and previo["tipo"] == "photo" and previo["autor"] == m["autor"] and previo["minuto"] == minuto:
            media = previo["media"] or f"wa{album + 1}"
            if not previo["media"]:
                al.con.execute("UPDATE mensajes SET media_group_id=? WHERE chat_id=? AND message_id=?", (media, chat_id, previo["id"]))
                album += 1
        else:
            media = None
        uid = int(hashlib.sha1(m["autor"].encode()).hexdigest()[:8], 16)
        al.guardar_nuevo({"chat_id": chat_id, "message_id": n, "grupo": grupo, "update_id": n,
                          "enviado_utc": AL.iso(enviado), "enviado_local": enviado.strftime("%Y-%m-%d %H:%M:%S"),
                          "usuario_id": uid, "usuario": m["autor"], "username": None, "texto": m["texto"],
                          "adjunto": tipo, "file_id": m["archivo"], "foto": foto, "foto_error": error,
                          "media_group_id": media, "responde_a": None, "editado": 0, "editado_utc": None})
        nuevos += 1
        previo = {"tipo": tipo, "autor": m["autor"], "minuto": minuto, "media": media, "id": n}
    al.con.close()
    return {"mensajes": nuevos, "fotos": sum(1 for m in mensajes if m["archivo"]), "fotos_faltantes": faltan}


def principal(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("chat"); p.add_argument("fotos"); p.add_argument("destino")
    p.add_argument("--chat-id", type=int, default=-1001); p.add_argument("--grupo", default="cierres")
    a = p.parse_args(argv)
    r = importar(a.chat, a.fotos, a.destino, a.chat_id, a.grupo)
    print(f"Importados {r['mensajes']} mensajes ({r['fotos']} con archivo adjunto) en {a.destino}/telegram")
    if r["fotos_faltantes"]:
        print(f"AVISO: {len(r['fotos_faltantes'])} archivos que el chat menciona no vienen en la carpeta, por ejemplo {r['fotos_faltantes'][:3]}")


if __name__ == "__main__":
    principal(sys.argv[1:])
