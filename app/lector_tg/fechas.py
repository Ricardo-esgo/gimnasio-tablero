"""Fecha de cada cierre y regla de «un cierre por fecha y turno». Código fijo: Claude solo lee las fotos y entrega lo que ve.

Lo que Claude debe entregar de cada foto (H2):
  pantalla (sistema de Windows): {"foto": id, "fecha": "AAAA-MM-DD" o None (la del reloj o la que se alcance a ver), "montos": [total, morralla, ...]}
  libreta:                       {"foto": id, "fecha": "AAAA-MM-DD" o None (la anotada), "montos": [total escrito, suma de renglones, ...]}

Cómo se decide la fecha de un cierre (decisión del 29-nov), en este orden:
  1. La de la pantalla de Windows.  2. La de la libreta (si la pantalla no trae).  3. La del día en que llegó el mensaje.
Cuando un reporte trae varios cierres (Jeremy manda lotes de 3 días), cada foto de pantalla se empareja con su foto de libreta por el
monto del cierre, que aparece en las dos.

Llave de un cierre: (fecha, turno). No puede haber dos:
  - mismo monto (diferencia de 5 pesos o menos): es el mismo cierre mandado otra vez, se RECHAZA (no se manda a la API);
  - monto distinto (más de 5 pesos): SÍ se registra, pero en rojo, explicando que está repetido y, cuando su fecha salió del día de
    llegada, que no se conoce la fecha real.
"""
import datetime

TOLERANCIA_ABS = 30.0        # pesos de diferencia que se aceptan entre el monto de la pantalla y el de la libreta
TOLERANCIA_REL = 0.10
TOLERANCIA_REPETIDO = 5.0    # pesos: misma fecha, turno y monto hasta esta diferencia = el mismo cierre
MARGEN = 10.0                # si otra pareja posible queda a menos de esto de la elegida, el emparejamiento es dudoso


def _fecha(valor):
    if valor in (None, ""):
        return None
    return valor if isinstance(valor, datetime.date) else datetime.date.fromisoformat(valor)


def _distancia(p, l):
    return min((abs(a - b) for a in p["montos"] for b in l["montos"]), default=None)


def emparejar(pantallas, libretas):
    """-> [(pantalla|None, libreta|None, dudas[])]. Una sola de cada: pareja directa. Varias: por menor diferencia de montos."""
    if len(pantallas) == 1 and len(libretas) == 1:
        return [(pantallas[0], libretas[0], [])]
    cand = sorted(((_distancia(p, l), i, j) for i, p in enumerate(pantallas) for j, l in enumerate(libretas)
                   if _distancia(p, l) is not None), key=lambda t: t[0])
    usadas_p, usadas_l, parejas = set(), set(), []
    for d, i, j in cand:
        if i in usadas_p or j in usadas_l:
            continue
        mayor = max(max(pantallas[i]["montos"], default=0), max(libretas[j]["montos"], default=0))
        if d > max(TOLERANCIA_ABS, TOLERANCIA_REL * mayor):
            continue
        otras = [dd for dd, ii, jj in cand if (ii == i) != (jj == j) and ii not in usadas_p and jj not in usadas_l]
        dudas = []
        if otras and min(otras) - d < MARGEN:
            dudas.append(f"El emparejamiento entre la foto de pantalla {pantallas[i]['foto']} y la de libreta {libretas[j]['foto']} no es claro "
                         "(hay otra pareja con montos parecidos).")
        usadas_p.add(i); usadas_l.add(j)
        parejas.append((pantallas[i], libretas[j], dudas))
    for i, p in enumerate(pantallas):
        if i not in usadas_p:
            parejas.append((p, None, [f"Falta la foto de la libreta que va con la pantalla {p['foto']}."]))
    for j, l in enumerate(libretas):
        if j not in usadas_l:
            parejas.append((None, l, [f"Falta la foto de la pantalla que va con la libreta {l['foto']}."]))
    return parejas


def fecha_del_cierre(pantalla, libreta, llegada_local, turno):
    """-> (fecha, origen, dudas). origen: pantalla | libreta | recepcion."""
    fp = _fecha(pantalla["fecha"]) if pantalla else None
    fl = _fecha(libreta["fecha"]) if libreta else None
    dudas = []
    if fp and fl and fp != fl:
        dudas.append(f"La fecha de la pantalla ({fp}) y la de la libreta ({fl}) no coinciden; se tomó la de la pantalla.")
    if fp:
        return fp, "pantalla", dudas
    if fl:
        return fl, "libreta", dudas
    dia = llegada_local.date()
    if turno == "V" and llegada_local.hour < 6:          # un reporte del V que llega pasada la medianoche es del día anterior
        dia -= datetime.timedelta(days=1)
    return dia, "recepcion", dudas


def cierres_del_reporte(pantallas, libretas, llegada_local, turno, forzar=None):
    """Un reporte -> cierres candidatos [{pantalla, libreta, fecha, origen_fecha, turno, dudas}] (todavía sin revisar repetidos).
    `turno` es «M»/«V» o una función (pantalla, libreta) -> «M»/«V» cuando cada cierre del reporte puede tener el suyo.
    `forzar`: {"foto_pantalla|foto_libreta": fecha} cuando el autor aclaró de qué fecha es el cierre; esa fecha manda sobre las fotos."""
    salida = []
    for p, l, dudas in emparejar(pantallas, libretas):
        t = turno(p, l) if callable(turno) else turno
        fecha, origen, d2 = fecha_del_cierre(p, l, llegada_local, t)
        clave = f"{p['foto'] if p else ''}|{l['foto'] if l else ''}"
        if forzar and clave in forzar:
            nueva = _fecha(forzar[clave])
            if nueva != fecha:
                d2 = d2 + [f"El autor aclaró que el cierre es del {nueva} (por las fotos y el mensaje se había calculado el {fecha}); se usó la fecha que indicó."]
            fecha, origen = nueva, "autor"
        salida.append({"pantalla": p["foto"] if p else None, "libreta": l["foto"] if l else None, "fecha": fecha, "origen_fecha": origen,
                       "turno": t, "dudas": dudas + d2})
    return salida


def marcar_repetidos(cierres, existentes=()):
    """Aplica la llave (fecha, turno). `existentes`: (fecha, turno) o (fecha, turno, total) de lo que ya está en el tablero.
    Cada cierre puede traer `total` (su monto). Llegan primero a la llave los de fecha vista en las fotos y después los de fecha de
    llegada; entre iguales, el orden recibido. Devuelve los mismos cierres con `estado` (verde | amarillo | rojo | rechazado) y
    `observaciones`; un cierre `rechazado` no se manda a la API."""
    ocupadas = {}
    for e in existentes:
        ocupadas.setdefault((_fecha(e[0]), e[1]), []).append(e[2] if len(e) > 2 else None)
    orden = sorted(range(len(cierres)), key=lambda i: (cierres[i]["origen_fecha"] == "recepcion", i))
    for i in orden:
        c = cierres[i]
        c["estado"], notas, c["motivos_rojo"] = "verde", list(c["dudas"]), []
        clave = (c["fecha"], c["turno"])
        if clave in ocupadas:
            total = c.get("total")
            if total is not None and any(t is not None and abs(t - total) <= TOLERANCIA_REPETIDO for t in ocupadas[clave]):
                c["estado"] = "rechazado"
                notas.append(f"Ya existe un cierre del turno {c['turno']} del {c['fecha']} con el mismo monto; es el mismo cierre mandado otra vez y no se carga.")
            else:
                c["estado"] = "rojo"
                ocupadas[clave].append(total)
                monto = "" if total is None else " con un monto distinto"
                if c["origen_fecha"] == "recepcion":
                    nota = (f"ERROR: no se conoce la fecha real de este cierre (en las fotos no se ve fecha; se usó el día en que llegó el mensaje, "
                            f"{c['fecha']}) y ya existe un cierre del turno {c['turno']} de ese día{monto}.")
                    c["motivos_rojo"].append({"codigo": "fecha_desconocida_repetido", "texto": nota})
                else:
                    nota = f"ERROR: cierre repetido{monto}. Ya existe un cierre del turno {c['turno']} del {c['fecha']} y solo puede haber uno por fecha y turno."
                    c["motivos_rojo"].append({"codigo": "repetido_monto", "texto": nota})
                notas.append(nota)
        else:
            ocupadas[clave] = [c.get("total")]
            if c["origen_fecha"] == "recepcion":
                c["estado"] = "amarillo"
                notas.append(f"La fecha no se ve en las fotos; se tomó el día en que llegó el mensaje ({c['fecha']}).")
            elif notas:
                c["estado"] = "amarillo"
        c["observaciones"] = " ".join(notas)
    return cierres
