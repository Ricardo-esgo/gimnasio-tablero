import os
import sqlite3
import sys

import config as CF
from . import receptor


def ver(n):
    """Muestra los últimos mensajes guardados (para revisar en QA qué está llegando)."""
    ruta = os.path.join(CF.texto("DB_DIR", "/datos"), "telegram", "mensajes.db")
    if not os.path.exists(ruta):
        sys.exit("Todavía no hay mensajes guardados.")
    con = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True)
    filas = con.execute("SELECT grupo, enviado_local, usuario, message_id, responde_a, media_group_id, editado, procesado, adjunto, foto, texto, foto_error "
                        "FROM mensajes ORDER BY enviado_utc DESC, message_id DESC LIMIT ?", (n,)).fetchall()
    for g, hora, usr, mid, resp, album, ed, proc, adj, foto, texto, error in reversed(filas):
        estado_foto = "" if foto or not adj else (" purgada" if error == "purgada" else " SIN DESCARGAR")
        extra = " ".join(filter(None, [f"responde a {resp}" if resp else "", f"álbum {album}" if album else "", "(editado)" if ed else "",
                                       f"[{adj}{estado_foto}]" if adj else "", "" if proc else "pendiente"]))
        print(f"{hora} {g:<12} #{mid} {usr}: {texto!r} {extra}")
    print(f"-- {len(filas)} mensajes")


def grupos(n):
    """Muestra los últimos reportes de cierre (mensajes agrupados por la regla de 2 minutos), su dueño y su turno."""
    from . import grupos as GR
    ruta = os.path.join(CF.texto("DB_DIR", "/datos"), "telegram", "mensajes.db")
    if not os.path.exists(ruta):
        sys.exit("Todavía no hay mensajes guardados.")
    con = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    reglas = receptor.reglas_desde_entorno()
    chats = receptor.leer_chats(os.environ.get("TG_CHATS", ""))
    print(f"Reporte = mensajes con no más de {reglas.ventana_seg / 60:g} min entre uno y otro")
    print(f"Turnos: {'QA (marca J = M, marca R = V; sin marca: persona u hora, minutos 40-50 = V)' if reglas.qa else 'producción (persona; si no, hora 21:30-23:30 = V)'}")
    for chat_id, c in chats.items():
        if "cierre" not in c["tipos"]:
            continue
        filas = con.execute("SELECT * FROM mensajes WHERE chat_id=? ORDER BY enviado_utc, message_id", (chat_id,)).fetchall()
        lista = GR.agrupar(filas, reglas.ventana_seg)[-n:]
        print(f"-- {c['alias']}: {len(lista)} reporte(s)")
        for g in lista:
            print("  " + reglas.describir(g))


if len(sys.argv) > 1 and sys.argv[1] == "--grupos":
    grupos(int(sys.argv[2]) if len(sys.argv) > 2 else 10)
    sys.exit(0)
if len(sys.argv) > 1 and sys.argv[1] == "--salud":
    sys.exit(0 if receptor.salud() else 1)
if len(sys.argv) > 1 and sys.argv[1] == "--ver":
    ver(int(sys.argv[2]) if len(sys.argv) > 2 else 20)
    sys.exit(0)
receptor.desde_entorno().correr()
