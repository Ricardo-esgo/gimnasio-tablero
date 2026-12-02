"""Pagos automáticos: la nómina semanal, el bono «Meta del mes» y los gastos recurrentes se generan solos como gastos.

Corre dentro del tablero (SERVICIO=tablero): una vez al arrancar y después todos los días a las PAGOS_HORA (6:00, hora de México).
Cada gasto generado nace SIN REVISAR y en VERDE (se aprueba en Revisión como cualquier otro) y, mientras no se diga otra cosa, en efectivo.

Qué toca cada día (`debidos`):
  - nómina: cada usuario activo con nómina y día de pago, el día de pago. Gasto tipo «Nómina», a su nombre.
  - bono:   el primer sábado del mes, por cada usuario activo con bono, SI los ingresos del mes anterior superan la meta de ese mes
            (la propia del mes o, si no tiene, la estándar). Si no la superó no se genera nada y queda una línea en el registro.
            Si el mes anterior aún tiene cierres sin revisar se espera y se reintenta (no se paga con cifras provisionales).
  - gastos recurrentes activos, según su periodicidad (ver recurrentes.py); solo a partir del día siguiente a su alta.

Garantías:
  - Idempotente: cada pago tiene una llave única (nomina:<usuario>:<fecha>, bono:<usuario>:<AAAA-MM del mes ganado>, recurrente:<id>:<fecha>)
    y la tabla pagos_automaticos guarda lo ya hecho. Correr dos veces no duplica, y un gasto que alguien borró en Revisión no se vuelve a crear.
  - Sin retroactivos: solo se consideran los días desde la última corrida (como máximo los últimos 7). La primera vez, solo hoy.
  - Reintentos: si un pago falla, cada día siguiente se vuelve a intentar, hasta 7 días seguidos desde su fecha. Al TERCER intento fallido se
    manda un aviso al chat de operaciones (qué pago es y cuántos intentos). Si todo va bien no se avisa nada. Si se agotan los 7 días se
    deja de intentar y, si no se había avisado, se avisa una última vez.
PAGOS_AUTOMATICOS=false apaga todo (por omisión está encendido, también en QA).
"""
import datetime
import hashlib
import threading
import time

import bd as BD
import recurrentes as R

DIAS_REINTENTO = 7
AVISO_EN_INTENTO = 3
CLAVE_ULTIMA = "pagos_ultima_corrida"


def _ymd(d):
    return d.isoformat()


def _mes_anterior(d):
    ultimo = d.replace(day=1) - datetime.timedelta(days=1)
    return ultimo.strftime("%Y-%m")


def debidos(con, dia):
    """Lo que toca pagar el día `dia` (date): lista de pagos con su llave. No toca la base."""
    salida = []
    for u in con.execute('SELECT "user", nomina, dia_pago, bono FROM usuarios WHERE activo=1'):
        if u["nomina"] and u["dia_pago"] == R.DIAS[dia.weekday()]:
            salida.append({"clave": f"nomina:{u['user']}:{_ymd(dia)}", "origen": "nomina", "fecha": dia, "personal": u["user"],
                           "tipo": "Nómina", "concepto": "Nómina semanal", "monto": float(u["nomina"]),
                           "descripcion": f"Nómina de {u['user']} ({_ymd(dia)})"})
        if u["bono"] and dia.weekday() == 5 and dia.day <= 7:
            mes = _mes_anterior(dia)
            salida.append({"clave": f"bono:{u['user']}:{mes}", "origen": "bono", "fecha": dia, "personal": u["user"], "mes": mes,
                           "tipo": "Nómina", "concepto": "Bono meta del mes", "monto": float(u["bono"]),
                           "descripcion": f"Bono meta del mes de {u['user']} ({mes})"})
    for g in con.execute("SELECT id, tipo, concepto, monto, forma_pago, periodicidad, dia_semana, primera_fecha, creado FROM gastos_recurrentes WHERE activo=1"):
        alta = (g["creado"] or "")[:10]
        if alta and _ymd(dia) <= alta:
            continue                                   # un gasto recién creado empieza a contar desde el día siguiente
        if R.toca(dict(g), dia):
            salida.append({"clave": f"recurrente:{g['id']}:{_ymd(dia)}", "origen": "recurrente", "fecha": dia, "personal": "Sistema",
                           "tipo": g["tipo"], "concepto": g["concepto"], "monto": float(g["monto"]), "forma_pago": g["forma_pago"],
                           "descripcion": f"{g['tipo']} · {g['concepto']} ({_ymd(dia)})"})
    return salida


def _evaluar_bono(con, p):
    """('ok', None) | ('omitido', motivo) | ('falla', motivo)"""
    mes = p["mes"]
    sin_revisar = con.execute("SELECT COUNT(*) FROM ingresos WHERE substr(fecha,1,7)=? AND revisado=0", (mes,)).fetchone()[0]
    if sin_revisar:
        return "falla", f"{mes} tiene {sin_revisar} cierre(s) sin revisar; el bono se calcula con el mes revisado"
    ingresos = con.execute("SELECT COALESCE(SUM(total),0) FROM ingresos WHERE substr(fecha,1,7)=?", (mes,)).fetchone()[0]
    meta = con.execute("SELECT meta_ingresos FROM metas WHERE periodo=?", (mes,)).fetchone()
    if meta is None or meta[0] is None:
        meta = con.execute("SELECT meta_ingresos FROM metas WHERE periodo='estandar'").fetchone()
    if meta is None or meta[0] is None:
        return "omitido", f"no hay meta de ingresos para {mes} (ni estándar)"
    if round(ingresos - meta[0], 2) <= 0:
        return "omitido", f"{mes}: ingresos {ingresos:,.2f} no superan la meta {meta[0]:,.2f}"
    return "ok", None


def _guardar_estado(con, p, estado, hoy, ahora, intentos=None, error=None, egreso_id=None, avisado=None):
    previo = con.execute("SELECT intentos, avisado FROM pagos_automaticos WHERE clave=?", (p["clave"],)).fetchone()
    con.execute("""INSERT INTO pagos_automaticos(clave, origen, descripcion, fecha_pago, estado, intentos, ultimo_dia, ultimo_error, avisado, egreso_id, actualizado)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(clave) DO UPDATE SET estado=excluded.estado, intentos=excluded.intentos, ultimo_dia=excluded.ultimo_dia,
                   ultimo_error=excluded.ultimo_error, avisado=excluded.avisado, egreso_id=excluded.egreso_id, actualizado=excluded.actualizado""",
                (p["clave"], p["origen"], p["descripcion"], _ymd(p["fecha"]), estado,
                 intentos if intentos is not None else (previo["intentos"] if previo else 0), _ymd(hoy), error,
                 avisado if avisado is not None else (previo["avisado"] if previo else 0), egreso_id, ahora))


def _generar(con, p, forma_nomina, hoy, ahora):
    """Crea el gasto y deja anotado el pago, todo en una transacción."""
    efectivo, electronico = (p["monto"], 0.0)
    if p["origen"] == "recurrente":
        efectivo, electronico = (p["monto"], 0.0) if p["forma_pago"] == "efectivo" else (0.0, p["monto"])
    elif forma_nomina == "electronico":
        efectivo, electronico = 0.0, p["monto"]
    con.execute("BEGIN IMMEDIATE")
    try:
        if con.execute("SELECT 1 FROM pagos_automaticos WHERE clave=? AND estado='generado'", (p["clave"],)).fetchone():
            con.execute("ROLLBACK")
            return None
        cur = con.execute("INSERT INTO egresos(fecha, personal, tipo, concepto, efectivo, electronico, revisado, estado) VALUES(?,?,?,?,?,?,0,'verde')",
                          (_ymd(p["fecha"]), p["personal"], p["tipo"], p["concepto"], efectivo, electronico))
        con.execute("INSERT OR IGNORE INTO bitacora(hora, tabla, registro_id, id_origen, huella, estado, observaciones, fuente) VALUES(?,?,?,?,?,?,?,?)",
                    (ahora, "egresos", cur.lastrowid, p["clave"], hashlib.sha256(p["clave"].encode()).hexdigest(), "verde",
                     "Generado automáticamente: " + p["descripcion"], "pagos automáticos"))
        _guardar_estado(con, p, "generado", hoy, ahora, egreso_id=cur.lastrowid)
        con.execute("COMMIT")
        return cur.lastrowid
    except BaseException:
        con.execute("ROLLBACK")
        raise


def corrida(ruta_db, hoy=None, avisar=None, log=print, forma_nomina="efectivo", reloj=None):
    """Una corrida del proceso. `avisar(texto)` manda un mensaje al chat de operaciones. Devuelve un resumen {generados, omitidos, fallos, avisos}."""
    hoy = hoy or datetime.date.today()
    ahora = BD.ahora_iso(reloj)
    resumen = {"generados": [], "omitidos": [], "fallos": [], "avisos": 0}
    con = BD.conectar(ruta_db)
    try:
        ultima = con.execute("SELECT valor FROM ajustes WHERE clave=?", (CLAVE_ULTIMA,)).fetchone()
        ultima = datetime.date.fromisoformat(ultima[0]) if ultima and ultima[0] else None
        piso = hoy - datetime.timedelta(days=DIAS_REINTENTO - 1)              # lo más viejo que aún se reintenta
        if ultima is None or ultima >= hoy:
            nacen_desde = hoy                                                 # primera vez, o repetición del mismo día: solo hoy puede generar pagos nuevos
        else:
            nacen_desde = max(ultima + datetime.timedelta(days=1), piso)     # tras días sin correr: desde la última corrida (máximo 7 días atrás)
        # los pendientes que ya pasaron de 7 días se abandonan
        for r in con.execute("SELECT * FROM pagos_automaticos WHERE estado='pendiente' AND fecha_pago < ?", (_ymd(piso),)).fetchall():
            con.execute("UPDATE pagos_automaticos SET estado='abandonado', actualizado=? WHERE clave=?", (ahora, r["clave"]))
            log(f"Pagos automáticos: se dejó de intentar «{r['descripcion']}» después de {DIAS_REINTENTO} días ({r['ultimo_error']}).")
            if not r["avisado"] and avisar:
                avisar(f"AVISO: no se pudo generar el pago «{r['descripcion']}» y ya se dejó de intentar (pasaron {DIAS_REINTENTO} días, {r['intentos']} intentos). "
                       f"Motivo: {r['ultimo_error']}. Hay que registrarlo a mano en el tablero.")
                resumen["avisos"] += 1
        viejos = [r["fecha_pago"] for r in con.execute("SELECT fecha_pago FROM pagos_automaticos WHERE estado='pendiente'")]
        dia = max(piso, min([nacen_desde] + [datetime.date.fromisoformat(f) for f in viejos]))
        while dia <= hoy:
            for p in debidos(con, dia):
                fila = con.execute("SELECT estado, intentos, ultimo_dia, avisado FROM pagos_automaticos WHERE clave=?", (p["clave"],)).fetchone()
                if fila and fila["estado"] in ("generado", "omitido", "abandonado"):
                    continue
                if not fila and dia < nacen_desde:
                    continue                                                  # sin retroactivos: solo lo que nace desde la última corrida
                try:
                    estado, motivo = ("ok", None)
                    if p["origen"] == "bono":
                        estado, motivo = _evaluar_bono(con, p)
                    if estado == "omitido":
                        con.execute("BEGIN IMMEDIATE")
                        _guardar_estado(con, p, "omitido", hoy, ahora, error=motivo)
                        con.execute("COMMIT")
                        resumen["omitidos"].append(p["clave"])
                        log(f"Pagos automáticos: {p['descripcion']} no se genera: {motivo}.")
                        continue
                    if estado == "falla":
                        raise RuntimeError(motivo)
                    egreso_id = _generar(con, p, forma_nomina, hoy, ahora)
                    if egreso_id:
                        resumen["generados"].append(p["clave"])
                        log(f"Pagos automáticos: generado «{p['descripcion']}» por ${p['monto']:,.2f} (gasto #{egreso_id}, sin revisar).")
                except Exception as e:
                    motivo = f"{type(e).__name__}: {e}"[:300] if not isinstance(e, RuntimeError) else str(e)[:300]
                    intentos = (fila["intentos"] if fila else 0) + (0 if fila and fila["ultimo_dia"] == _ymd(hoy) else 1)
                    avisado = fila["avisado"] if fila else 0
                    try:
                        con.execute("BEGIN IMMEDIATE")
                        if intentos >= AVISO_EN_INTENTO and not avisado and avisar:
                            avisar(f"AVISO: no se pudo generar el pago «{p['descripcion']}». Intentos: {intentos}. Motivo: {motivo}. "
                                   f"Se sigue intentando cada día hasta {DIAS_REINTENTO} días; si no sale, hay que registrarlo a mano.")
                            avisado = 1
                            resumen["avisos"] += 1
                        _guardar_estado(con, p, "pendiente", hoy, ahora, intentos=intentos, error=motivo, avisado=avisado)
                        con.execute("COMMIT")
                    except Exception as e2:
                        try:
                            con.execute("ROLLBACK")
                        except Exception:
                            pass
                        log(f"AVISO: no pude anotar el fallo de «{p['descripcion']}»: {e2}")
                    resumen["fallos"].append(p["clave"])
                    log(f"Pagos automáticos: falló «{p['descripcion']}» (intento {intentos}): {motivo}")
            dia += datetime.timedelta(days=1)
        con.execute("INSERT INTO ajustes(clave, valor) VALUES(?,?) ON CONFLICT(clave) DO UPDATE SET valor=excluded.valor", (CLAVE_ULTIMA, _ymd(hoy)))
    finally:
        con.close()
    return resumen


def segundos_hasta(hora, ahora=None):
    """Segundos hasta la próxima vez que el reloj marque `hora` (0-23.99)."""
    ahora = ahora or datetime.datetime.now()
    h = int(hora)
    objetivo = ahora.replace(hour=h, minute=int(round((hora - h) * 60)), second=0, microsecond=0)
    if objetivo <= ahora:
        objetivo += datetime.timedelta(days=1)
    return (objetivo - ahora).total_seconds()


def iniciar(ruta_db, carpeta_tg, alias_alertas, hora, forma_nomina, log, parar=lambda: False):
    """Hilo del proceso diario: corre ya (al arrancar) y después todos los días a `hora`."""
    def avisar(texto):
        import os
        from lector_tg import almacen as AL
        if not os.path.exists(os.path.join(carpeta_tg, "mensajes.db")):
            log("AVISO: no hay receptor de Telegram todavía; no pude avisar al chat de operaciones: " + texto)
            return
        al = AL.Almacen(carpeta_tg)
        try:
            al.encolar_salida(alias_alertas, texto)
        finally:
            al.con.close()

    def hilo():
        espera = 0
        while not parar():
            time.sleep(espera)
            try:
                corrida(ruta_db, avisar=avisar, log=log, forma_nomina=forma_nomina)
            except Exception as e:
                log(f"AVISO: falló la corrida de pagos automáticos: {type(e).__name__}: {e}")
            espera = segundos_hasta(hora) + 1
    t = threading.Thread(target=hilo, daemon=True, name="pagos-automaticos")
    t.start()
    return t
