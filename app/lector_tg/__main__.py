import os
import sqlite3
import sys

from . import receptor


def ver(n):
    """Muestra los últimos mensajes guardados (para revisar en QA qué está llegando)."""
    ruta = os.path.join(os.environ.get("DB_DIR", "/datos"), "telegram", "mensajes.db")
    if not os.path.exists(ruta):
        sys.exit("Todavía no hay mensajes guardados.")
    con = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True)
    filas = con.execute("SELECT grupo, enviado_local, usuario, message_id, responde_a, media_group_id, editado, procesado, adjunto, foto, texto "
                        "FROM mensajes ORDER BY enviado_utc DESC, message_id DESC LIMIT ?", (n,)).fetchall()
    for g, hora, usr, mid, resp, album, ed, proc, adj, foto, texto in reversed(filas):
        extra = " ".join(filter(None, [f"responde a {resp}" if resp else "", f"álbum {album}" if album else "", "(editado)" if ed else "",
                                       f"[{adj}{'' if foto or not adj else ' SIN DESCARGAR'}]" if adj else "", "" if proc else "pendiente"]))
        print(f"{hora} {g:<12} #{mid} {usr}: {texto!r} {extra}")
    print(f"-- {len(filas)} mensajes")


if len(sys.argv) > 1 and sys.argv[1] == "--salud":
    sys.exit(0 if receptor.salud() else 1)
if len(sys.argv) > 1 and sys.argv[1] == "--ver":
    ver(int(sys.argv[2]) if len(sys.argv) > 2 else 20)
    sys.exit(0)
r, dias = receptor.desde_entorno()
r.correr(dias)
