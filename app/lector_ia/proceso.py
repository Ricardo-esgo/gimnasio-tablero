"""De un reporte de Telegram (mensajes agrupados) a los registros de cierre listos para la API de ingresos.

  reporte -> lectura de Claude (con caché) -> fecha de cada cierre (lector_tg/fechas.py) -> cifras (conciliar.py) -> un cierre por
  fecha y turno -> registro `ingresos` (id_origen estable: si se reprocesa, la API responde «sin_cambios»).
"""
import hashlib
import json
import os

from lector_tg import fechas as FE
from lector_tg import grupos as GR

from . import conciliar as CC
from . import contrato as CO
from .ejecutor import ErrorLectura

PEOR = {"verde": 0, "amarillo": 1, "rojo": 2}


class SinLectura(Exception):
    """No hay lectura guardada y no se permitió pedirla a Claude."""


def _hora(m, zona):
    return GR._utc(m["enviado_utc"]).astimezone(zona).strftime("%H:%M")


def fotos_del_reporte(grupo, almacen):
    """[(nombre, ruta)] de las fotos que se pueden leer, y [avisos] de las que no."""
    fotos, avisos = [], []
    for m in grupo["mensajes"]:
        if m["adjunto"] != "photo":
            continue
        if not m["foto"]:
            avisos.append(f"El mensaje #{m['message_id']} trae una foto que no está disponible ({m['foto_error'] or 'sin descargar'}).")
            continue
        fotos.append((os.path.basename(m["foto"]), almacen.ruta_foto(m["foto"])))
    return fotos, avisos


def leer(grupo, almacen, zona, ejecutor, cache):
    fotos, avisos = fotos_del_reporte(grupo, almacen)
    if not fotos:
        return None, avisos
    ruta = os.path.join(cache, f"{grupo['chat_id']}_{grupo['id']}.json") if cache else None
    if ruta and os.path.exists(ruta):
        with open(ruta, encoding="utf-8") as f:
            lectura, errores = CO.validar(json.load(f), [n for n, _ in fotos])
        if errores:
            raise ErrorLectura("la lectura guardada ya no cumple el contrato: " + "; ".join(errores[:5]))
        return lectura, avisos
    if ejecutor is None:
        raise SinLectura(f"el reporte #{grupo['id']} no tiene lectura guardada")
    mensajes = [{"autor": m["usuario"], "hora": _hora(m, zona), "texto": m["texto"]} for m in grupo["mensajes"]]
    lectura = ejecutor.leer(fotos, mensajes)
    if ruta:
        os.makedirs(cache, exist_ok=True)
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump(lectura, f, ensure_ascii=False, indent=1)
    return lectura, avisos


def _montos_pantalla(s):
    return [x for x in (s["total"], s["morralla"]) if x is not None]


def _montos_libreta(l):
    """Montos con los que se identifica el cierre en la libreta: la suma de sus líneas y lo que la persona escribió."""
    esc = l["escrito"]
    escritos = [esc["total"]] if esc["total"] is not None else []
    if esc["productos"] is not None or esc["membresias"] is not None:
        escritos.append((esc["productos"] or 0) + (esc["membresias"] or 0))
    return [sum(x["monto"] for x in l["lineas"])] + escritos


def procesar_reporte(grupo, almacen, reglas, ejecutor=None, existentes=(), cache=None):
    """-> {reporte, tipo: cierre|comprobantes|otro|error, cierres: [registro de la API + detalle], avisos}"""
    zona = reglas.zona
    turno, origen_turno = reglas.turno(grupo)
    base = {"reporte": grupo["id"], "chat_id": grupo["chat_id"], "turno": turno, "origen_turno": origen_turno, "dueno": grupo["dueno"],
            "mensajes": [m["message_id"] for m in grupo["mensajes"]], "cierres": [], "avisos": []}
    try:
        lectura, avisos = leer(grupo, almacen, zona, ejecutor, cache)
    except SinLectura as e:
        return {**base, "tipo": "sin_lectura", "avisos": [str(e)]}
    except ErrorLectura as e:
        return {**base, "tipo": "error", "avisos": [str(e)]}
    except Exception as e:           # un reporte con problemas no debe detener a los demás
        return {**base, "tipo": "error", "avisos": [f"{type(e).__name__}: {e}"]}
    base["avisos"] += avisos
    if lectura is None:
        return {**base, "tipo": "otro"}
    pantallas = [{"foto": s["foto"], "fecha": s["fecha"], "montos": _montos_pantalla(s)} for s in lectura["sistemas"]]
    libretas = [{"foto": l["foto"], "fecha": l["fecha"], "montos": _montos_libreta(l)} for l in lectura["libretas"]]
    if not pantallas and not libretas:
        return {**base, "tipo": "comprobantes" if lectura["comprobantes"] else "otro", "lectura": lectura}

    llegada = GR._utc(grupo["mensajes"][0]["enviado_utc"]).astimezone(zona).replace(tzinfo=None)
    candidatos = FE.cierres_del_reporte(pantallas, libretas, llegada, turno)
    por_foto_l = {l["foto"]: l for l in lectura["libretas"]}
    por_foto_s = {s["foto"]: s for s in lectura["sistemas"]}
    for c in candidatos:
        otras = list(c["dudas"]) + (lectura["dudas"] if len(candidatos) == 1 else [])
        comprobantes = lectura["comprobantes"] if len(candidatos) == 1 else []
        if len(candidatos) > 1 and lectura["comprobantes"]:
            otras.append("El reporte trae varios cierres y comprobantes de pago: los comprobantes no se asignaron a ninguno; revisa el electrónico.")
        cifras = CC.conciliar(por_foto_l.get(c["libreta"]), por_foto_s.get(c["pantalla"]), comprobantes, otras)
        c.update(cifras)
        c["total"] = sum(cifras[k] for k in ("mem_efectivo", "mem_electronico", "mer_efectivo", "mer_electronico"))      # el excedente no es parte del monto del cierre
        c["estado_cifras"], c["obs_cifras"] = cifras["estado"], cifras["observaciones"]
    FE.marcar_repetidos(candidatos, existentes)

    autor = grupo["mensajes"][0]["usuario"].split()[0] if grupo["mensajes"] else ""
    for n, c in enumerate(candidatos, 1):
        estado = c["estado"] if c["estado"] == "rechazado" else max(c["estado"], c["estado_cifras"], key=PEOR.get)
        obs = " ".join(x for x in (c["obs_cifras"], c["observaciones"] if c["observaciones"] != c["obs_cifras"] else "") if x)
        id_origen = "tg:" + hashlib.sha1(f"{grupo['chat_id']}|{grupo['id']}|{c['pantalla']}|{c['libreta']}".encode()).hexdigest()[:12]
        c["registro"] = {"tabla": "ingresos", "id_origen": id_origen, "fecha": str(c["fecha"]), "turno": turno, "personal": autor,
                         **{k: c[k] for k in ("mem_efectivo", "mem_electronico", "mer_efectivo", "mer_electronico", "excedente")},
                         "estado": "rojo" if estado == "rechazado" else estado, "observaciones": obs,
                         "fuente": {"chat_id": grupo["chat_id"], "mensajes": base["mensajes"], "fotos": [f for f in (c["pantalla"], c["libreta"]) if f]}}
        c["estado_final"], c["n"] = estado, n
        base["cierres"].append({k: (str(v) if k == "fecha" else v) for k, v in c.items() if k not in ("dudas",)})
    return {**base, "tipo": "cierre", "lectura": lectura}
