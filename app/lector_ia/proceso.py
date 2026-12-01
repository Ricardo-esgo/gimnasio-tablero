"""De un reporte de Telegram (mensajes agrupados) a los registros de cierre listos para la API de ingresos.

  reporte -> lectura de Claude (con caché) -> fecha de cada cierre (lector_tg/fechas.py) -> cifras (conciliar.py) -> un cierre por
  fecha y turno -> registro `ingresos` (id_origen estable: si se reprocesa, la API responde «sin_cambios»).
"""
import datetime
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
        if not errores:
            return lectura, avisos
        if ejecutor is None:
            raise ErrorLectura("la lectura guardada ya no cumple el contrato: " + "; ".join(errores[:5]))
        # con lector disponible: la lectura guardada es de otras fotos (al reporte llegó algo más); se lee otra vez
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


def _clave_lineas(libreta):
    return sorted((l["monto"], l["categoria"]) for l in libreta["lineas"])


def sin_libretas_repetidas(libretas):
    """Dos fotos de la misma hoja (mismas líneas) con cifras escritas distintas son la misma libreta corregida: se queda la última.
    -> (libretas, avisos)"""
    avisos, salida = [], []
    for l in libretas:
        previa = next((x for x in salida if x["lineas"] and _clave_lineas(x) == _clave_lineas(l)), None)
        if previa is None:
            salida.append(l)
            continue
        salida[salida.index(previa)] = l
        if previa["escrito"] != l["escrito"]:
            avisos.append(f"La hoja de la libreta se fotografió dos veces con cifras escritas distintas (total {previa['escrito']['total']} y "
                          f"{l['escrito']['total']}); se tomó la última foto, que es la corrección.")
    return salida, avisos


def unir_pantallas(pantallas_lectura, libretas):
    """Una libreta y varias pantallas del sistema cuya suma da el monto de la libreta: caja reabierta en el mismo turno, es UN cierre con la
    suma. -> (sistemas, avisos)"""
    if len(libretas) != 1 or len(pantallas_lectura) < 2:
        return pantallas_lectura, []
    l = libretas[0]
    esc = l["escrito"]
    montos = [sum(x["monto"] for x in l["lineas"])]
    if esc["productos"] is not None and esc["membresias"] is not None:
        montos.append(esc["productos"] + esc["membresias"])
    total = sum(s["total"] or 0 for s in pantallas_lectura)
    if any(abs((s["total"] or 0) - m) <= 30 for s in pantallas_lectura for m in montos):
        return pantallas_lectura, []                      # alguna pantalla sola ya corresponde a la libreta: no se une
    if not any(abs(total - m) <= 1 for m in montos):
        return pantallas_lectura, []
    primera = pantallas_lectura[0]
    unida = {**primera, "total": total, "renglones": [r for s in pantallas_lectura for r in s["renglones"]],
             "morralla": max((s["morralla"] for s in pantallas_lectura if s["morralla"] is not None), default=None),
             "fecha": next((s["fecha"] for s in pantallas_lectura if s["fecha"]), None),
             "fotos_unidas": [s["foto"] for s in pantallas_lectura]}
    return [unida], [f"Hubo {len(pantallas_lectura)} pantallas del sistema en el mismo turno ("
                     + " y ".join(f"{s['total']:g}" for s in pantallas_lectura) + f"): se sumaron como un solo cierre de {total:g} (caja reabierta)."]


def turno_por_horario(local):
    """(fecha, turno) del horario de un aviso de pago: M de 6:00 a 15:00 y V de 15:00 a 23:00; de 23:00 a 6:00 cuenta como V del día anterior
    (a partir de las 23:00 y hasta la medianoche, del mismo día)."""
    hora = local.hour + local.minute / 60
    if 6 <= hora < 15:
        return local.date(), "M"
    if hora >= 15:
        return local.date(), "V"
    return local.date() - datetime.timedelta(days=1), "V"


def comprobantes_sueltos(grupo, lectura, zona):
    """Avisos de pago de un reporte que no es cierre -> [{monto, fecha, turno, foto}] con el cierre al que pertenecen (por la hora del mensaje)."""
    por_foto = {os.path.basename(m["foto"]): m for m in grupo["mensajes"] if m["foto"]}
    salida = []
    for c in lectura["comprobantes"]:
        m = por_foto.get(c["foto"]) or grupo["mensajes"][0]
        fecha, turno = turno_por_horario(GR._utc(m["enviado_utc"]).astimezone(zona))
        salida.append({"monto": c["monto"], "fecha": fecha, "turno": turno, "foto": c["foto"], "detalle": c.get("detalle", "")})
    return salida


def obtener_lectura(grupo, almacen, zona, ejecutor, cache):
    """-> (lectura | None, avisos, error | None). Lee con Claude (o de la caché) las fotos del reporte."""
    try:
        lectura, avisos = leer(grupo, almacen, zona, ejecutor, cache)
        return lectura, avisos, None
    except SinLectura as e:
        return None, [], ("sin_lectura", str(e))
    except ErrorLectura as e:
        return None, [], ("error", str(e))
    except Exception as e:           # un reporte con problemas no debe detener a los demás
        return None, [], ("error", f"{type(e).__name__}: {e}")


def combinar_lecturas(vieja, nueva):
    """El autor mandó fotos nuevas para aclarar un cierre: las nuevas sustituyen a las del mismo tipo (libreta o sistema); lo demás se conserva."""
    reemplaza = bool(nueva["libretas"] or nueva["sistemas"])
    return {"fotos": vieja["fotos"] + nueva["fotos"],
            "libretas": nueva["libretas"] or vieja["libretas"],
            "sistemas": nueva["sistemas"] or vieja["sistemas"],
            "comprobantes": vieja["comprobantes"] + nueva["comprobantes"],
            "gastos": vieja["gastos"] + nueva["gastos"],
            "dudas": nueva["dudas"] + ([] if reemplaza else vieja["dudas"]),
            "explicacion": nueva.get("explicacion") or vieja.get("explicacion")}


def _recortar(lectura, nombres, comprobantes_sin_asignar=False):
    """La lectura de un lote reducida a las fotos de UN cierre."""
    nota = [{"texto": "El lote traía varios cierres y comprobantes de pago: los comprobantes no se asignaron a ningún cierre; revisa el electrónico.",
             "afecta_monto": True}] if comprobantes_sin_asignar else []
    return {"fotos": [f for f in lectura["fotos"] if f["foto"] in nombres], "libretas": [l for l in lectura["libretas"] if l["foto"] in nombres],
            "sistemas": [dict(s) for s in lectura["sistemas"] if s["foto"] in nombres], "comprobantes": [], "gastos": [], "dudas": nota,
            "explicacion": lectura.get("explicacion")}


def partir(grupo, lectura):
    """Un lote que trae VARIOS cierres (varias parejas pantalla-libreta) -> [{"grupo", "lectura"}], uno por cierre y en orden de llegada, cada uno con sus
    propios mensajes y sus propias fotos; None si es un solo cierre (o ninguna pareja está completa: ahí se pregunta lo que falta como siempre).
    Los textos y las fotos que no son de ningún cierre (comprobantes, etc.) se quedan con el primero.
    Dos pantallas con la MISMA fecha de reloj (las fotografiaron el mismo día) no distinguen un cierre de otro: esa fecha se descarta y manda la de la libreta.
    Cada parte trae `sin_reloj`: las pantallas cuya fecha se descartó (quien llama lo recuerda, porque al atender el cierre siguiente esa foto ya viene sola)."""
    libretas_l, _ = sin_libretas_repetidas(lectura["libretas"])
    sistemas_l, _ = unir_pantallas(lectura["sistemas"], libretas_l)
    pantallas = [{"foto": s["foto"], "fecha": s["fecha"], "montos": _montos_pantalla(s)} for s in sistemas_l]
    libretas = [{"foto": l["foto"], "fecha": l["fecha"], "montos": _montos_libreta(l)} for l in libretas_l]
    parejas = FE.emparejar(pantallas, libretas)
    if len(parejas) < 2 or not any(p and l for p, l, _ in parejas):
        return None
    por_foto_l = {l["foto"]: l for l in lectura["libretas"]}
    duplicadas = {}
    for f in lectura["fotos"]:
        if f.get("duplicada_de"):
            duplicadas.setdefault(f["duplicada_de"], []).append(f["foto"])
    relojes = [s["fecha"] for s in sistemas_l if s["fecha"]]
    repetidos = {f for f in relojes if relojes.count(f) > 1}
    por_nombre = {os.path.basename(m["foto"]): m for m in grupo["mensajes"] if m["foto"]}
    nombres_pareja = []
    for p, l, _ in parejas:
        nombres = set()
        for x in (p, l):
            if x:
                nombres.add(x["foto"])
        if p:
            nombres |= set((next((s for s in sistemas_l if s["foto"] == p["foto"]), {}) or {}).get("fotos_unidas", []))
        if l:                                                         # la misma hoja fotografiada otra vez (con su corrección) va con su pareja
            nombres |= {x["foto"] for x in lectura["libretas"] if x["foto"] != l["foto"] and x["lineas"] and _clave_lineas(x) == _clave_lineas(por_foto_l[l["foto"]])}
        for n in list(nombres):
            nombres |= set(duplicadas.get(n, []))
        nombres_pareja.append(nombres)
    suyos = [[m for n, m in por_nombre.items() if n in nombres] for nombres in nombres_pareja]
    llegada = lambda m: (m["enviado_utc"], m["message_id"])
    orden = sorted(range(len(parejas)), key=lambda i: min((llegada(m) for m in suyos[i]), default=("9999", 0)))
    asignados = {m["message_id"] for ms in suyos for m in ms}
    resto = [m for m in grupo["mensajes"] if m["message_id"] not in asignados]
    partes = []
    for lugar, i in enumerate(orden):
        mensajes = sorted(suyos[i] + (resto if lugar == 0 else []), key=llegada)
        if not mensajes:
            continue
        rec = _recortar(lectura, nombres_pareja[i], comprobantes_sin_asignar=bool(lugar == 0 and lectura["comprobantes"]))
        sin_reloj = []
        for sis in rec["sistemas"]:
            if sis["fecha"] in repetidos:
                sis["fecha"] = None
                sin_reloj.append(sis["foto"])
        partes.append({"grupo": {"id": mensajes[0]["message_id"], "chat_id": grupo["chat_id"], "mensajes": mensajes, "dueno": grupo["dueno"]}, "lectura": rec,
                       "sin_reloj": sin_reloj})
    return partes if len(partes) > 1 else None


def procesar_reporte(grupo, almacen, reglas, ejecutor=None, existentes=(), cache=None, bolsa=(), previa=None, forzar_fechas=None, aclaraciones=()):
    """-> {reporte, tipo: cierre|comprobantes|otro|error|sin_lectura, cierres: [registro de la API + detalle], avisos}

    `bolsa`: avisos de pago de otros reportes (ver `comprobantes_sueltos`); se suman al cierre de su fecha y turno.
    `previa`: resultado de `obtener_lectura` si ya se leyó.
    `forzar_fechas`: {"foto_pantalla|foto_libreta": fecha} que el autor aclaró. `aclaraciones`: frases del autor que se anotan en las observaciones
    de los cierres que no quedaron verdes."""
    zona = reglas.zona
    turno, origen_turno = reglas.turno(grupo)
    base = {"reporte": grupo["id"], "chat_id": grupo["chat_id"], "turno": turno, "origen_turno": origen_turno, "dueno": grupo["dueno"],
            "mensajes": [m["message_id"] for m in grupo["mensajes"]], "cierres": [], "avisos": []}
    lectura, avisos, error = previa or obtener_lectura(grupo, almacen, zona, ejecutor, cache)
    if error:
        return {**base, "tipo": error[0], "avisos": [error[1]]}
    base["avisos"] += avisos
    if lectura is None:
        return {**base, "tipo": "otro"}
    libretas_l, av_lib = sin_libretas_repetidas(lectura["libretas"])
    sistemas_l, av_sis = unir_pantallas(lectura["sistemas"], libretas_l)
    pantallas = [{"foto": s["foto"], "fecha": s["fecha"], "montos": _montos_pantalla(s)} for s in sistemas_l]
    libretas = [{"foto": l["foto"], "fecha": l["fecha"], "montos": _montos_libreta(l)} for l in libretas_l]
    if not pantallas and not libretas:
        return {**base, "tipo": "comprobantes" if lectura["comprobantes"] else "otro", "lectura": lectura}

    llegada = GR._utc(grupo["mensajes"][0]["enviado_utc"]).astimezone(zona).replace(tzinfo=None)
    por_foto_l = {l["foto"]: l for l in libretas_l}
    por_foto_s = {s["foto"]: s for s in sistemas_l}
    origenes = {}
    avisos_turno = {}

    def turno_del_cierre(p, l):
        """Nivel 1: el nombre arriba de la libreta. Si no hay o no se reconoce, el turno del reporte (marca, persona u hora)."""
        nombre = por_foto_l[l["foto"]].get("nombre_arriba") if l else None
        clave = (p["foto"] if p else None, l["foto"] if l else None)
        t_nombre = reglas.turno_libreta(nombre) if nombre and hasattr(reglas, "turno_libreta") else None
        if t_nombre:
            origenes[clave] = "libreta"
            if origen_turno == "persona" and t_nombre != turno:
                avisos_turno[clave] = (f"El turno sale del nombre de la libreta ({nombre}: {t_nombre}), pero el mensaje lo mandó "
                                       f"{grupo['mensajes'][0]['usuario'] or 'otra persona'}, que corresponde al turno {turno}.")
            return t_nombre
        origenes[clave] = origen_turno
        if origen_turno == "hora":
            avisos_turno[clave] = "No se pudo saber el turno por la libreta ni por quién lo mandó; se asignó por la hora de llegada del mensaje."
        elif nombre:
            avisos_turno[clave] = f"El nombre de la libreta («{nombre}») no se reconoció; el turno salió de {'la marca J/R' if origen_turno == 'prefijo' else 'quién lo mandó'}."
        return turno

    candidatos = FE.cierres_del_reporte(pantallas, libretas, llegada, turno_del_cierre, forzar_fechas)
    for c in candidatos:
        clave = (c["pantalla"], c["libreta"])
        c["origen_turno"] = origenes.get(clave, origen_turno)
        if clave in avisos_turno:
            c["dudas"] = list(c["dudas"]) + [avisos_turno[clave]]
    for c in candidatos:
        dudas_ia = lectura["dudas"] if len(candidatos) == 1 else []
        otras = list(c["dudas"]) + av_lib + av_sis + [d["texto"] for d in dudas_ia if d["afecta_monto"]]
        solo_notas = [d["texto"] for d in dudas_ia if not d["afecta_monto"]]
        comprobantes = list(lectura["comprobantes"]) if len(candidatos) == 1 else []
        if len(candidatos) > 1 and lectura["comprobantes"]:
            otras.append("El reporte trae varios cierres y comprobantes de pago: los comprobantes no se asignaron a ninguno; revisa el electrónico.")
        sueltos = [x for x in bolsa if not x.get("usado") and x["fecha"] == c["fecha"] and x["turno"] == c["turno"]]
        for x in sueltos:
            x["usado"] = True
            comprobantes.append({"monto": x["monto"]})
        cifras = CC.conciliar(por_foto_l.get(c["libreta"]), por_foto_s.get(c["pantalla"]), comprobantes, otras, solo_notas)
        if sueltos:
            cifras["observaciones"] = (cifras["observaciones"] + " Comprobantes de pago de otros mensajes sumados a este cierre: "
                                       + ", ".join(f"{x['monto']:,.0f}" for x in sueltos) + ".").strip()
        c.update(cifras)
        c["rojos_cifras"] = c.pop("motivos_rojo")
        c["total"] = sum(cifras[k] for k in ("mem_efectivo", "mem_electronico", "mer_efectivo", "mer_electronico"))      # el excedente no es parte del monto del cierre
        c["estado_cifras"], c["obs_cifras"] = cifras["estado"], cifras["observaciones"]
    FE.marcar_repetidos(candidatos, existentes)

    autor = (grupo["mensajes"][0]["usuario"] or "").split()[0] if grupo["mensajes"] and (grupo["mensajes"][0]["usuario"] or "").split() else ""
    for n, c in enumerate(candidatos, 1):
        estado = c["estado"] if c["estado"] == "rechazado" else max(c["estado"], c["estado_cifras"], key=PEOR.get)
        obs = " ".join(x for x in (c["obs_cifras"], c["observaciones"] if c["observaciones"] != c["obs_cifras"] else "") if x)
        if estado != "verde" and aclaraciones:
            obs = (obs + " " + " ".join(aclaraciones)).strip()
        id_origen = "tg:" + hashlib.sha1(f"{grupo['chat_id']}|{grupo['id']}|{c['pantalla']}|{c['libreta']}".encode()).hexdigest()[:12]
        fotos = [f for f in (c["pantalla"], c["libreta"]) if f] + list((por_foto_s.get(c["pantalla"]) or {}).get("fotos_unidas", [])[1:])
        c["registro"] = {"tabla": "ingresos", "id_origen": id_origen, "fecha": str(c["fecha"]), "turno": c["turno"], "personal": autor,
                         **{k: c[k] for k in ("mem_efectivo", "mem_electronico", "mer_efectivo", "mer_electronico", "excedente")},
                         "estado": "rojo" if estado == "rechazado" else estado, "observaciones": obs,
                         "fuente": {"chat_id": grupo["chat_id"], "mensajes": base["mensajes"], "fotos": fotos}}
        c["motivos_rojo"] = c["rojos_cifras"] + c["motivos_rojo"]
        c["estado_final"], c["n"] = estado, n
        base["cierres"].append({k: (str(v) if k == "fecha" else v) for k, v in c.items() if k not in ("dudas", "rojos_cifras")})
    return {**base, "tipo": "cierre", "lectura": lectura}
