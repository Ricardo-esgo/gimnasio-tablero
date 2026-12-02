"""Lo que muestra la pantalla «Salud del sistema» (solo perfil admin): cómo están los tres servicios y lo que los rodea.

Todo se LEE de la carpeta de datos que comparten los tres contenedores (latidos, mensajes.db, kpis.db, respaldos, disco); aquí no se escribe nada
ni se llama a servicios de fuera (Telegram, Claude): eso sería una prueba por demanda y es un paso aparte.

Cada sección trae un `estado`: «ok», «aviso», «error» o «sin_datos» (no hay de dónde leerlo, por ejemplo si el perfil de Telegram no está
encendido). Los umbrales son las constantes de abajo: si en la práctica avisan de más o de menos, se ajustan aquí.
"""
import datetime
import os
import shutil
import sqlite3
import time

import logs as LG

# ---- umbrales (segundos, salvo que diga otra cosa)
TG_AVISO, TG_ERROR = 180, 600                    # el receptor late cada ciclo; 180 s es el límite del healthcheck de Docker
IA_AVISO, IA_ERROR = 900, 1800                   # la lectura late cada vuelta; 900 s es el límite del healthcheck
PENDIENTE_AVISO, PENDIENTE_ERROR = 2 * 3600, 24 * 3600     # mensajes de Telegram sin leer; 24 h es también el aviso del propio receptor
SALIDA_AVISO, SALIDA_ERROR = 5 * 60, 30 * 60               # mensajes del bot que no han salido
REV_DIAS_AVISO, REV_DIAS_ERROR, REV_CANTIDAD = 3, 7, 10    # registros en rojo/amarillo sin revisar: antigüedad (días) y cantidad
PAGOS_DIAS_SIN_CORRER = 2                                  # el proceso de pagos corre a diario
DISCO_AVISO, DISCO_ERROR = 10.0, 5.0                       # % libre
DISCO_MIN_MB = 500
PESO = {"ok": 0, "sin_datos": 0, "aviso": 1, "error": 2}


def _epoch(iso):
    """'2026-12-02T18:30:00Z' -> segundos desde 1970 (None si no se entiende)."""
    try:
        return datetime.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def _por_edad(edad, aviso, error):
    return "ok" if edad < aviso else "aviso" if edad < error else "error"


def _solo_lectura(ruta):
    if not os.path.exists(ruta):
        return None
    try:
        con = sqlite3.connect(f"file:{ruta}?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        return con
    except sqlite3.Error:
        return None


def _tam_carpeta(ruta, tope_archivos=50000):
    total, n = 0, 0
    for raiz, _, nombres in os.walk(ruta):
        for nombre in nombres:
            n += 1
            if n > tope_archivos:
                return total
            try:
                total += os.path.getsize(os.path.join(raiz, nombre))
            except OSError:
                pass
    return total


def _tam(ruta):
    try:
        return os.path.getsize(ruta)
    except OSError:
        return 0


# ---------------------------------------------------------------- servicios

def servicios(db_dir, inicio_tablero, ahora):
    carpeta_tg = os.path.join(db_dir, "telegram")
    salida = []

    t_ini = LG.inicio("tablero", {"DB_DIR": db_dir}) or inicio_tablero
    salida.append({"id": "tablero", "nombre": LG.NOMBRES["tablero"], "estado": "ok", "visto_seg": 0, "limite_seg": None,
                   "en_linea_seg": max(0, int(ahora - t_ini)), "detalle": "Responde: este mismo tablero está contestando."})

    # Receptor de Telegram: late en el archivo «vivo» cada vuelta
    ruta_vivo = os.path.join(carpeta_tg, "vivo")
    ini_tg = LG.inicio("telegram", {"DB_DIR": db_dir})
    if not os.path.exists(ruta_vivo):
        s = {"estado": "sin_datos", "visto_seg": None,
             "detalle": "Sin señales: el perfil «telegram» no está encendido o el receptor todavía no ha arrancado."}
    else:
        try:
            edad = max(0, ahora - os.path.getmtime(ruta_vivo))
        except OSError:
            edad = None
        if edad is None:
            s = {"estado": "sin_datos", "visto_seg": None, "detalle": "No se pudo leer su latido."}
        else:
            est = _por_edad(edad, TG_AVISO, TG_ERROR)
            s = {"estado": est, "visto_seg": int(edad),
                 "detalle": "Late con normalidad." if est == "ok" else "Tarda en dar señales de vida: revisa su log y que Telegram responda."}
    s.update(id="telegram", nombre=LG.NOMBRES["telegram"], limite_seg=TG_AVISO, en_linea_seg=max(0, int(ahora - ini_tg)) if ini_tg and s["estado"] != "sin_datos" else None)
    salida.append(s)

    # Lectura con Claude: late en la tabla estado de mensajes.db (clave lectura_viva)
    ini_ia = LG.inicio("ia", {"DB_DIR": db_dir})
    con = _solo_lectura(os.path.join(carpeta_tg, "mensajes.db"))
    ultimo = None
    if con is not None:
        try:
            r = con.execute("SELECT valor FROM estado WHERE clave='lectura_viva'").fetchone()
            ultimo = _epoch(r["valor"]) if r else None
        except sqlite3.Error:
            ultimo = None
        finally:
            con.close()
    if ultimo is None:
        s = {"estado": "sin_datos", "visto_seg": None, "detalle": "Sin señales: el perfil «ia» no está encendido o la lectura todavía no ha arrancado."}
    else:
        edad = max(0, ahora - ultimo)
        est = _por_edad(edad, IA_AVISO, IA_ERROR)
        s = {"estado": est, "visto_seg": int(edad),
             "detalle": "Lee con normalidad." if est == "ok" else "Tarda en dar señales de vida: revisa su log, el token de Claude y la conexión a internet."}
    s.update(id="ia", nombre=LG.NOMBRES["ia"], limite_seg=IA_AVISO, en_linea_seg=max(0, int(ahora - ini_ia)) if ini_ia and s["estado"] != "sin_datos" else None)
    salida.append(s)
    return salida


# ---------------------------------------------------------------- base y registros por revisar

def base(con, ruta_db):
    return {"tamano": _tam(ruta_db) + _tam(ruta_db + "-wal"), "ingresos": con.execute("SELECT COUNT(*) FROM ingresos").fetchone()[0],
            "egresos": con.execute("SELECT COUNT(*) FROM egresos").fetchone()[0], "usuarios_activos": con.execute("SELECT COUNT(*) FROM usuarios WHERE activo=1").fetchone()[0],
            "esquema": con.execute("PRAGMA user_version").fetchone()[0]}


def por_revisar(con, hoy):
    """Registros en rojo o amarillo que nadie ha aprobado, por tabla, con su antigüedad."""
    filas, peor, rojos_total, amar_total, mas_viejo = [], "ok", 0, 0, 0
    for tabla in ("ingresos", "egresos"):
        d = {"tabla": tabla, "rojo": 0, "amarillo": 0, "desde": None, "dias": 0}
        for estado, n, desde in con.execute(f"SELECT estado, COUNT(*), MIN(fecha) FROM {tabla} WHERE revisado=0 AND estado IN ('rojo','amarillo') GROUP BY estado"):
            d[estado] = n
            if desde and (d["desde"] is None or desde < d["desde"]):
                d["desde"] = desde
        if d["desde"]:
            try:
                d["dias"] = max(0, (hoy - datetime.date.fromisoformat(str(d["desde"])[:10])).days)
            except ValueError:
                d["dias"] = 0
        rojos_total += d["rojo"]
        amar_total += d["amarillo"]
        mas_viejo = max(mas_viejo, d["dias"])
        filas.append(d)
    total = rojos_total + amar_total
    if total == 0:
        estado, detalle = "ok", "No hay registros en rojo ni en amarillo sin revisar."
    elif mas_viejo >= REV_DIAS_ERROR or rojos_total >= REV_CANTIDAD:
        estado, detalle = "error", f"{rojos_total} en rojo y {amar_total} en amarillo sin revisar; el más viejo lleva {mas_viejo} días."
    elif mas_viejo >= REV_DIAS_AVISO or total >= REV_CANTIDAD:
        estado, detalle = "aviso", f"{rojos_total} en rojo y {amar_total} en amarillo sin revisar; el más viejo lleva {mas_viejo} días."
    else:
        estado, detalle = "ok", f"{rojos_total} en rojo y {amar_total} en amarillo, recientes: aún dentro del plazo."
    return {"estado": estado, "detalle": detalle, "rojos": rojos_total, "amarillos": amar_total, "mas_viejo_dias": mas_viejo, "tablas": filas}


# ---------------------------------------------------------------- Telegram y lectura

def telegram(db_dir, ahora):
    ruta = os.path.join(db_dir, "telegram", "mensajes.db")
    con = _solo_lectura(ruta)
    vacio = {"estado": "sin_datos", "detalle": "Todavía no hay datos de Telegram en la carpeta compartida.", "pendientes": 0, "pendiente_seg": None,
             "salida_pendiente": 0, "salida_seg": None, "salida_errores": 0, "reportes_con_error": 0, "reportes_reintentando": 0, "aclaraciones": 0, "chats": []}
    if con is None:
        return vacio
    out = dict(vacio, estado="ok", detalle="")
    try:
        n, viejo = con.execute("SELECT COUNT(*), MIN(enviado_utc) FROM mensajes WHERE procesado=0").fetchone()
        out["pendientes"], out["pendiente_seg"] = n, (int(ahora - _epoch(viejo)) if viejo and _epoch(viejo) else None)
        n, viejo = con.execute("SELECT COUNT(*), MIN(creado_utc) FROM salida WHERE enviado_utc IS NULL AND error IS NULL").fetchone()
        out["salida_pendiente"], out["salida_seg"] = n, (int(ahora - _epoch(viejo)) if viejo and _epoch(viejo) else None)
        desde = datetime.datetime.fromtimestamp(ahora - 86400, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        out["salida_errores"] = con.execute("SELECT COUNT(*) FROM salida WHERE error IS NOT NULL AND creado_utc>=?", (desde,)).fetchone()[0]
        out["reportes_con_error"] = con.execute("SELECT COUNT(*) FROM registro_errores WHERE estado='error'").fetchone()[0]
        out["reportes_reintentando"] = con.execute("SELECT COUNT(*) FROM registro_errores WHERE estado<>'error'").fetchone()[0]
        out["aclaraciones"] = con.execute("SELECT COUNT(*) FROM aclaraciones WHERE estado='esperando'").fetchone()[0]
        for f in con.execute("SELECT c.chat_id, c.titulo, c.tipo, (SELECT MAX(recibido_utc) FROM mensajes m WHERE m.chat_id=c.chat_id) AS ultimo, "
                             "(SELECT COUNT(*) FROM mensajes m WHERE m.chat_id=c.chat_id) AS n FROM chats_vistos c ORDER BY ultimo DESC"):
            t = _epoch(f["ultimo"])
            out["chats"].append({"id": f["chat_id"], "titulo": f["titulo"] or str(f["chat_id"]), "tipo": f["tipo"], "mensajes": f["n"],
                                 "ultimo_seg": int(ahora - t) if t else None})
        r = con.execute("SELECT MAX(enviado_utc) FROM enviados").fetchone()[0]
        out["bot_ultimo_seg"] = int(ahora - _epoch(r)) if r and _epoch(r) else None
    except sqlite3.Error:
        return dict(vacio, detalle="No se pudo leer la base de Telegram (puede estar en uso; se reintenta sola).")
    finally:
        con.close()
    problemas = []
    est = "ok"

    def sube(nuevo, texto):
        nonlocal est
        problemas.append(texto)
        est = nuevo if PESO[nuevo] > PESO[est] else est

    if out["pendiente_seg"] is not None and out["pendientes"]:
        e = _por_edad(out["pendiente_seg"], PENDIENTE_AVISO, PENDIENTE_ERROR)
        if e != "ok":
            sube(e, f"{out['pendientes']} mensaje(s) sin leer; el más viejo lleva {_dur(out['pendiente_seg'])}.")
    if out["salida_seg"] is not None and out["salida_pendiente"]:
        e = _por_edad(out["salida_seg"], SALIDA_AVISO, SALIDA_ERROR)
        if e != "ok":
            sube(e, f"{out['salida_pendiente']} mensaje(s) del bot sin salir; el más viejo lleva {_dur(out['salida_seg'])} (¿Telegram no responde?).")
    if out["salida_errores"]:
        sube("aviso", f"{out['salida_errores']} mensaje(s) del bot no se pudieron enviar en las últimas 24 h.")
    if out["reportes_con_error"]:
        sube("error", f"{out['reportes_con_error']} reporte(s) en «Error tablero» (Revisión) esperan que alguien los reenvíe o los capture a mano.")
    elif out["reportes_reintentando"]:
        sube("aviso", f"{out['reportes_reintentando']} reporte(s) se están reintentando.")
    out["estado"] = est
    out["detalle"] = " ".join(problemas) if problemas else "Sin pendientes: todo lo recibido se leyó y todo lo del bot salió."
    return out


def _dur(seg):
    seg = int(seg)
    if seg < 90:
        return f"{seg} s"
    if seg < 5400:
        return f"{round(seg / 60)} min"
    if seg < 172800:
        return f"{seg / 3600:.1f} h"
    return f"{seg // 86400} días"


# ---------------------------------------------------------------- pagos automáticos

def pagos(con, activos, hoy):
    d = {"activos": bool(activos), "ultima_corrida": None, "pendientes": 0, "abandonados_recientes": 0, "generados_ultimos_30": 0}
    r = con.execute("SELECT valor FROM ajustes WHERE clave='pagos_ultima_corrida'").fetchone()
    d["ultima_corrida"] = r[0] if r and r[0] else None
    d["pendientes"] = con.execute("SELECT COUNT(*) FROM pagos_automaticos WHERE estado='pendiente'").fetchone()[0]
    corte = (hoy - datetime.timedelta(days=30)).isoformat()
    d["abandonados_recientes"] = con.execute("SELECT COUNT(*) FROM pagos_automaticos WHERE estado='abandonado' AND fecha_pago>=?", (corte,)).fetchone()[0]
    d["generados_ultimos_30"] = con.execute("SELECT COUNT(*) FROM pagos_automaticos WHERE estado='generado' AND fecha_pago>=?", (corte,)).fetchone()[0]
    if not activos:
        d.update(estado="aviso", detalle="Los pagos automáticos están APAGADOS (PAGOS_AUTOMATICOS=false): no se generan nómina, bonos ni gastos recurrentes.")
    elif d["abandonados_recientes"]:
        d.update(estado="error", detalle=f"{d['abandonados_recientes']} pago(s) se dejaron de intentar tras 7 días sin lograrse (últimos 30 días): hay que registrarlos a mano.")
    elif d["pendientes"]:
        d.update(estado="aviso", detalle=f"{d['pendientes']} pago(s) pendientes; se reintentan cada día hasta 7 días.")
    elif d["ultima_corrida"] and (hoy - datetime.date.fromisoformat(d["ultima_corrida"])).days > PAGOS_DIAS_SIN_CORRER:
        d.update(estado="aviso", detalle=f"El proceso de pagos no corre desde el {d['ultima_corrida']}.")
    else:
        d.update(estado="ok", detalle="Al corriente." if d["ultima_corrida"] else "Aún no ha corrido (corre al arrancar y cada día).")
    return d


# ---------------------------------------------------------------- respaldos y disco

def respaldos(carpeta, cada_horas, conservar, ahora):
    archivos = sorted(f for f in (os.listdir(carpeta) if os.path.isdir(carpeta) else []) if f.startswith("kpis-") and f.endswith(".db"))
    d = {"cada_horas": cada_horas, "conservar": conservar, "cuantos": len(archivos), "ultimo": None, "ultimo_seg": None, "tamano": 0}
    if archivos:
        ruta = os.path.join(carpeta, archivos[-1])
        try:
            m = os.path.getmtime(ruta)
            d.update(ultimo=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(m)), ultimo_seg=int(ahora - m), tamano=os.path.getsize(ruta))
        except OSError:
            pass
    if cada_horas <= 0:
        d.update(estado="aviso", detalle="Los respaldos automáticos están apagados (RESPALDO_HORAS=0).")
    elif not archivos:
        d.update(estado="aviso", detalle="Todavía no hay ningún respaldo.")
    elif d["ultimo_seg"] is not None and d["ultimo_seg"] > cada_horas * 3600 * 4:
        d.update(estado="error", detalle=f"El último respaldo tiene {_dur(d['ultimo_seg'])}: debería haber uno cada {cada_horas:g} h.")
    elif d["ultimo_seg"] is not None and d["ultimo_seg"] > cada_horas * 3600 * 2 + 3600:
        d.update(estado="aviso", detalle=f"El último respaldo tiene {_dur(d['ultimo_seg'])}: debería haber uno cada {cada_horas:g} h.")
    else:
        d.update(estado="ok", detalle=f"Último respaldo hace {_dur(d['ultimo_seg'])}; se guardan {len(archivos)} (máximo {conservar}).")
    return d


def disco(db_dir, ruta_db, carpeta_respaldos):
    try:
        u = shutil.disk_usage(db_dir)
    except OSError:
        return {"estado": "sin_datos", "detalle": "No se pudo leer el espacio del disco."}
    libre_pct = 100.0 * u.free / u.total if u.total else 0.0
    d = {"total": u.total, "usado": u.used, "libre": u.free, "libre_pct": round(libre_pct, 1),
         "base": _tam(ruta_db) + _tam(ruta_db + "-wal"), "respaldos": _tam_carpeta(carpeta_respaldos) if os.path.isdir(carpeta_respaldos) else 0,
         "telegram": _tam_carpeta(os.path.join(db_dir, "telegram")) if os.path.isdir(os.path.join(db_dir, "telegram")) else 0,
         "logs": LG.espacio({"DB_DIR": db_dir})}
    mb = u.free / 1048576
    if libre_pct < DISCO_ERROR or mb < DISCO_MIN_MB / 2:
        d.update(estado="error", detalle=f"Queda {libre_pct:.1f}% libre ({_tam_texto(u.free)}): la base y los respaldos pueden dejar de escribirse.")
    elif libre_pct < DISCO_AVISO or mb < DISCO_MIN_MB:
        d.update(estado="aviso", detalle=f"Queda {libre_pct:.1f}% libre ({_tam_texto(u.free)}).")
    else:
        d.update(estado="ok", detalle=f"{libre_pct:.1f}% libre ({_tam_texto(u.free)} de {_tam_texto(u.total)}).")
    return d


def _tam_texto(b):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if b < 1024 or u == "TB":
            return f"{b:.0f} {u}" if u == "B" else f"{b:.1f} {u}"
        b /= 1024


# ---------------------------------------------------------------- todo junto

def reunir(con, ruta_db, db_dir, carpeta_respaldos, config, inicio_tablero, ahora=None):
    """El cuadro completo. `config`: dict con pagos_activos, respaldo_horas, respaldos_conservar y lo demás que se muestra tal cual."""
    ahora = time.time() if ahora is None else ahora
    hoy = datetime.date.fromtimestamp(ahora)
    secciones = {
        "servicios": servicios(db_dir, inicio_tablero, ahora),
        "revision": por_revisar(con, hoy),
        "telegram": telegram(db_dir, ahora),
        "pagos": pagos(con, config.get("pagos_activos", True), hoy),
        "respaldos": respaldos(carpeta_respaldos, config.get("respaldo_horas", 24.0), config.get("respaldos_conservar", 14), ahora),
        "disco": disco(db_dir, ruta_db, carpeta_respaldos),
    }
    puntos = []
    for s in secciones["servicios"]:
        if s["estado"] in ("aviso", "error"):
            puntos.append({"nivel": s["estado"], "donde": s["nombre"], "texto": s["detalle"]})
    for clave, nombre in (("revision", "Registros por revisar"), ("telegram", "Telegram"), ("pagos", "Pagos automáticos"), ("respaldos", "Respaldos"), ("disco", "Disco")):
        s = secciones[clave]
        if s["estado"] in ("aviso", "error"):
            puntos.append({"nivel": s["estado"], "donde": nombre, "texto": s["detalle"]})
    puntos.sort(key=lambda p: -PESO[p["nivel"]])
    general = "error" if any(p["nivel"] == "error" for p in puntos) else "aviso" if puntos else "ok"
    secciones.update(general=general, puntos=puntos, base=base(con, ruta_db), config=config,
                     generado=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ahora)))
    return secciones
