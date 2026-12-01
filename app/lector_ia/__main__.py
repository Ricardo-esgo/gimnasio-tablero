"""Simulación de la lectura sobre mensajes ya guardados (de Telegram o importados de WhatsApp). No registra nada.

  python -m lector_ia --simular CARPETA [--leer claude|guardadas] [--limite N] [--desde AAAA-MM-DD] [--mes AAAA-MM] [--salida resultado.json] [--contra Data_Base.xlsx]

CARPETA es la que contiene telegram/mensajes.db (DB_DIR). Las lecturas de Claude se guardan en CARPETA/lector_ia/lecturas y se reutilizan.
Variables: TG_CHATS, TG_TURNOS_PERSONAL, TG_AMBIENTE, TG_VENTANA_MIN (como el receptor); IA_MODELO, IA_EJECUTABLE.
"""
import argparse
import collections
import datetime
import json
import os
import sqlite3
import sys

from lector_tg import almacen as AL
from lector_tg import grupos as GR
from lector_tg import receptor

from . import proceso as PR
from .ejecutor import ClaudeCLI

CIFRAS = ("mem_efectivo", "mem_electronico", "mer_efectivo", "mer_electronico", "excedente")


def referencia(ruta_excel, mes=None):
    """Lo ya capturado a mano: {(fecha, turno): {cifra: monto}} desde la hoja `Detalle Ingresos` de un Data_Base.xlsx."""
    import openpyxl
    wb = openpyxl.load_workbook(ruta_excel, data_only=True, read_only=True)
    ref = collections.defaultdict(lambda: dict.fromkeys(CIFRAS, 0.0))
    columnas = {"membrecias": ("mem_efectivo", "mem_electronico"), "mercancias": ("mer_efectivo", "mer_electronico"), "excedente": ("excedente", "excedente")}
    for f in wb["Detalle Ingresos"].iter_rows(min_row=4, values_only=True):
        if not f[0] or f[1] not in ("M", "V") or f[3] not in columnas:
            continue
        fecha = f[0].date().isoformat() if hasattr(f[0], "date") else str(f[0])[:10]
        if mes and not fecha.startswith(mes):
            continue
        ef, el = columnas[f[3]]
        ref[(fecha, f[1])][ef] += float(f[4] or 0)
        if el != ef:
            ref[(fecha, f[1])][el] += float(f[5] or 0)
        else:
            ref[(fecha, f[1])][ef] += float(f[5] or 0)
    return ref


def comparar(resultados, ref):
    """Compara los cierres propuestos con lo capturado a mano. -> (lista de filas, resumen)"""
    filas, vistos = [], set()
    for r in resultados:
        for c in r["cierres"]:
            if c["estado_final"] == "rechazado":
                continue
            reg = c["registro"]
            llave = (reg["fecha"], reg["turno"])
            esperado = ref.get(llave)
            estado = "sin referencia" if esperado is None else ("repetido" if llave in vistos else "")
            if esperado is None:
                # ¿es el mismo cierre con la fecha corrida un día? (el Excel usó el día de envío; la regla nueva, la fecha de las fotos)
                for dias in (1, -1):
                    otra = (str(datetime.date.fromisoformat(reg["fecha"]) + datetime.timedelta(days=dias)), reg["turno"])
                    cand = ref.get(otra)
                    if cand is not None and otra not in vistos and all(abs(reg[k] - cand[k]) <= 0.5 for k in CIFRAS):
                        estado, llave = f"fecha distinta ({'+' if dias > 0 else ''}{dias} día en lo capturado)", otra
                        break
            difs = {k: round(reg[k] - esperado[k], 2) for k in CIFRAS if esperado and abs(reg[k] - esperado[k]) > 0.5}
            if esperado is not None and llave not in vistos:
                estado = "coincide" if not difs else "difiere"
            vistos.add(llave)
            filas.append({"fecha": reg["fecha"], "turno": reg["turno"], "reporte": r["reporte"], "estado": estado, "semaforo": reg["estado"], "diferencias": difs})
    faltan = sorted(k for k in ref if k not in vistos)
    resumen = collections.Counter(f["estado"] for f in filas)
    resumen["sin lectura en la referencia"] = len(faltan)
    return filas, dict(resumen), faltan


def principal(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--simular", metavar="CARPETA")
    p.add_argument("--vivo", action="store_true", help="lee los reportes que llegan por Telegram (ver lector_ia/vivo.py)")
    p.add_argument("--salud", action="store_true", help="termina bien si la lectura en vivo está viva (para el healthcheck de Docker)")
    p.add_argument("--leer", choices=("claude", "guardadas"), default="guardadas")
    p.add_argument("--limite", type=int); p.add_argument("--desde"); p.add_argument("--mes", help="AAAA-MM de lo capturado a mano que se compara (por omisión, el del primer reporte)"); p.add_argument("--salida"); p.add_argument("--contra")
    a = p.parse_args(argv)
    if a.salud:
        from . import vivo
        sys.exit(0 if vivo.salud() else 1)
    if a.vivo:
        from . import vivo
        return vivo.correr()
    if not a.simular:
        p.error("indica --simular CARPETA o --vivo")
    carpeta = a.simular
    if os.environ.get("HOME"):
        os.makedirs(os.environ["HOME"], exist_ok=True)       # Claude Code guarda ahí su configuración
    con = sqlite3.connect(f"file:{os.path.join(carpeta, 'telegram', 'mensajes.db')}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    al = AL.Almacen(os.path.join(carpeta, "telegram"))
    reglas = receptor.reglas_desde_entorno()
    chats = receptor.leer_chats(os.environ.get("TG_CHATS", ""))
    ejecutor = ClaudeCLI(os.environ.get("IA_EJECUTABLE", "claude"), os.environ.get("IA_MODELO") or None) if a.leer == "claude" else None
    cache = os.path.join(carpeta, "lector_ia", "lecturas")
    resultados, existentes = [], []
    for chat_id, c in chats.items():
        if "cierre" not in c["tipos"]:
            continue
        filas = con.execute("SELECT * FROM mensajes WHERE chat_id=? ORDER BY enviado_utc, message_id", (chat_id,)).fetchall()
        grupos = [g for g in GR.agrupar(filas, reglas.ventana_seg)
                  if any(m["adjunto"] == "photo" for m in g["mensajes"])
                  and not (a.desde and GR._utc(g["mensajes"][0]["enviado_utc"]).date().isoformat() < a.desde)]
        if a.limite:
            grupos = grupos[:a.limite]
        # 1.ª pasada: leer todos los reportes (los avisos de pago hay que conocerlos antes de cerrar la cuenta de cada turno)
        lecturas = {}
        for i, g in enumerate(grupos, 1):
            lecturas[g["id"]] = PR.obtener_lectura(g, al, reglas.zona, ejecutor, cache)
            print(f"leído {i}/{len(grupos)} (reporte #{g['id']})", file=sys.stderr, flush=True)
        bolsa = []
        for g in grupos:
            lectura, _, error = lecturas[g["id"]]
            if lectura and not lectura["libretas"] and not lectura["sistemas"]:
                bolsa += PR.comprobantes_sueltos(g, lectura, reglas.zona)
        # 2.ª pasada: cuentas
        for g in grupos:
            r = PR.procesar_reporte(g, al, reglas, ejecutor, existentes, cache, bolsa, previa=lecturas[g["id"]])
            existentes += [(c2["registro"]["fecha"], c2["registro"]["turno"], c2["total"]) for c2 in r["cierres"] if c2["estado_final"] != "rechazado"]
            resultados.append(r)
            for c2 in r["cierres"]:
                reg = c2["registro"]
                print(f"reporte #{r['reporte']:<4} {reg['fecha']} {reg['turno']} {reg['personal']:<8} {c2['estado_final']:<9} "
                      f"mem {reg['mem_efectivo']:g}+{reg['mem_electronico']:g}  mer {reg['mer_efectivo']:g}+{reg['mer_electronico']:g}  exc {reg['excedente']:g}")
            if not r["cierres"]:
                print(f"reporte #{r['reporte']:<4} {r['tipo']}" + (f": {r['avisos'][0]}" if r["avisos"] else ""))
        sin_usar = [x for x in bolsa if not x.get("usado")]
        for x in sin_usar:
            print(f"AVISO: comprobante de {x['monto']:,.0f} ({x['fecha']} {x['turno']}) sin cierre al que asignarlo")
    resumen = collections.Counter(r["tipo"] for r in resultados)
    print("-- reportes:", dict(resumen))
    if a.contra:
        filas, res, faltan = comparar([r for r in resultados if r["tipo"] == "cierre"], referencia(a.contra, a.mes or con.execute("SELECT substr(MIN(enviado_utc), 1, 7) FROM mensajes").fetchone()[0]))
        print("-- contra lo capturado a mano:", res)
        for f in filas:
            if f["estado"] in ("difiere", "sin referencia", "repetido"):
                print(f"   {f['fecha']} {f['turno']} #{f['reporte']} {f['estado']} {f['diferencias'] or ''}")
        if faltan:
            print("   capturado a mano pero sin cierre leído:", ", ".join(f"{d} {t}" for d, t in faltan[:30]))
    if a.salida:
        with open(a.salida, "w", encoding="utf-8") as f:
            json.dump(resultados, f, ensure_ascii=False, indent=1, default=str)


if __name__ == "__main__":
    principal(sys.argv[1:])
