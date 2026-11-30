"""Pantalla «error tablero» de Revisión: reportes de Telegram que la lectura no pudo registrar.

La lectura (lector_ia) los anota en la tabla `registro_errores` de telegram/mensajes.db, que está en la misma carpeta de datos que el tablero.
Aquí solo se LEE esa tabla y se pide reenviar (una bandera que la lectura atiende en su siguiente vuelta, unos 20 s); nunca se escribe otra cosa.
"""
import json
import os
import sqlite3

COLUMNAS = ("chat_id", "message_id", "tipo", "fecha", "personal", "total", "detalle", "estado", "intentos", "motivo", "siguiente_utc",
            "reenviar", "creado_utc", "actualizado_utc")


def _conectar(ruta):
    if not os.path.exists(ruta):
        return None
    con = sqlite3.connect(ruta, timeout=5)
    con.row_factory = sqlite3.Row
    return con


def listar(ruta):
    """-> [{id, tipo, fecha, personal, total, estatus, intentos, motivo, reenviando, ...}], vacío si todavía no hay lectura o no hay errores."""
    con = _conectar(ruta)
    if con is None:
        return []
    try:
        filas = con.execute(f"SELECT {','.join(COLUMNAS)} FROM registro_errores ORDER BY creado_utc, message_id").fetchall()
    except sqlite3.OperationalError:                                   # la tabla se crea cuando arranca la lectura
        return []
    finally:
        con.close()
    salida = []
    for f in filas:
        try:
            cierres = json.loads(f["detalle"] or "[]")
        except ValueError:
            cierres = []
        fechas = sorted({c["fecha"] for c in cierres}) or ([f["fecha"]] if f["fecha"] else [])
        total = round(sum(c["total"] for c in cierres), 2) if cierres else f["total"]
        salida.append({"id": f"{f['chat_id']}:{f['message_id']}", "tipo": f["tipo"], "fecha": ", ".join(fechas), "personal": f["personal"], "total": total,
                       "cierres": len(cierres), "estatus": f["estado"], "intentos": f["intentos"], "motivo": f["motivo"],
                       "siguiente": f["siguiente_utc"], "reenviando": bool(f["reenviar"])})
    return salida


def reenviar(ruta, ids=None):
    """Pide reintentar ya los reportes dados (lista de «chat_id:message_id») o todos (ids=None). Devuelve cuántos quedaron marcados."""
    con = _conectar(ruta)
    if con is None:
        return 0
    try:
        con.isolation_level = None
        if ids is None:
            return con.execute("UPDATE registro_errores SET reenviar=1").rowcount
        n = 0
        for i in ids:
            chat, _, msg = str(i).partition(":")
            if chat.lstrip("-").isdigit() and msg.isdigit():
                n += con.execute("UPDATE registro_errores SET reenviar=1 WHERE chat_id=? AND message_id=?", (int(chat), int(msg))).rowcount
        return n
    except sqlite3.OperationalError:
        return 0
    finally:
        con.close()
