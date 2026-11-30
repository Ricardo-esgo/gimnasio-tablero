"""Conciliación de un cierre: a partir de lo que Claude LEYÓ (libreta, sistema, comprobantes) calcula, con reglas fijas, las cinco cifras del
cierre y su estado. Claude no hace cuentas: solo transcribe. (Reglas del Excel mensual, pasos G e I, ajustadas con la lectura de noviembre.)

Cifras del cierre: mem_efectivo, mem_electronico, mer_efectivo, mer_electronico, excedente.

  1. TOTAL del cierre. Normalmente es el del SISTEMA. Se acepta cuando lo que la persona declaró en caja cuadra con él:
         declarado = total − electrónico            (caja normal)
         declarado = total, con electrónico > 0     (error de captura: la morralla no descontó las transferencias; no es excedente)
     «Declarado» es el total que escribió la libreta y la morralla del sistema. Si el sistema NO cuadra con lo declarado pero la libreta
     (productos + membresías escritos, o la suma de sus líneas) sí, se registra la libreta: casi siempre una venta que no se capturó en el
     sistema (o una cancelada). Si ninguno cuadra, se registra el sistema y la diferencia es EXCEDENTE.
  2. Reparto del total entre membresías y mercancías: con los renglones del sistema (el sistema manda); cada renglón se identifica con las
     líneas de la libreta y, si no aparece, por ser del mismo monto que las membresías de esa libreta. Sin renglones se usan las líneas de la libreta.
  3. Electrónico: el mayor entre las marcas de la libreta y los comprobantes (nunca se suman). Si no hay ninguno, lo que la libreta escribió
     como «N transferencias». Lo que exceda las marcas va a mercancías si es menor a una visita ($50) y a membresías si no, con aviso.
  4. Excedente = declarado − (total − electrónico), faltante en negativo. Se explica sin ser excedente con un gasto del fondo anotado en
     la libreta (600 − 30 agua). Un faltante/sobrante anotado por escrito («Jeremy faltó $120») se registra como tal, con aviso.
  5. Estado: verde = todo cuadra (las dudas de lectura que otra foto corrobora solo se anotan) · amarillo = el ingreso cuadra pero hay algo por
     verificar · rojo = no cuadra o falta una foto.
"""

import itertools

TOL = 1.0                       # pesos de diferencia que se toleran al comparar cifras
VISITA = 50.0                   # lo mínimo que cuesta una membresía (visita): un pago electrónico menor es de mercancías


def _num(x):
    return None if x is None else float(x)


def _suma(lineas, categoria, solo_electronico=False):
    return sum(float(l["monto"]) for l in lineas if l.get("categoria") == categoria and (l.get("electronico") or not solo_electronico))


def _m(x):
    return f"{x:,.0f}" if abs(x - round(x)) < 0.005 else f"{x:,.2f}"


def _cerca(a, b):
    return a is not None and b is not None and abs(a - b) <= TOL


def _combinacion(objetivo, montos, maximo=4):
    """Índices de una combinación de 2 a `maximo` montos que suma `objetivo`, o None."""
    for n in range(2, min(maximo, len(montos)) + 1):
        for idx in itertools.combinations(range(len(montos)), n):
            if abs(sum(montos[i] for i in idx) - objetivo) < 0.005:
                return idx
    return None


def clasificar_renglones(renglones, lineas):
    """Renglones del sistema -> (membresías, mercancías, no_reconocidos). Se emparejan con las líneas de la libreta: mismo monto; un renglón que
    es la suma de varias líneas (30 = 15 + 15); o una línea que es la suma de varios renglones (1,050 = 3 × 350). Lo que no se empareja es
    membresía si es del mismo monto que alguna membresía de la libreta, y mercancía si no."""
    libres = [(float(l["monto"]), l.get("categoria")) for l in lineas]
    precios = {m for m, c in libres if c == "membresia"}
    rest = [float(r) for r in renglones]
    mem = pro = 0.0
    # 1) mismo monto
    for r in list(rest):
        hit = next((x for x in libres if x[0] == r), None)
        if hit:
            libres.remove(hit); rest.remove(r)
            mem, pro = (mem + r, pro) if hit[1] == "membresia" else (mem, pro + r)
    # 2) un renglón = varias líneas de la libreta
    for r in sorted(rest, reverse=True):
        idx = _combinacion(r, [m for m, _ in libres])
        if idx:
            cats = [libres[i][1] for i in idx]
            membresia = sum(libres[i][0] for i in idx if libres[i][1] == "membresia") * 2 > r
            libres = [x for i, x in enumerate(libres) if i not in idx]; rest.remove(r)
            mem, pro = (mem + r, pro) if membresia else (mem, pro + r)
    # 3) una línea = varios renglones
    for m, c in sorted(libres, reverse=True):
        idx = _combinacion(m, rest)
        if idx:
            rest = [r for i, r in enumerate(rest) if i not in idx]
            libres.remove((m, c))
            mem, pro = (mem + m, pro) if c == "membresia" else (mem, pro + m)
    # 4) el resto
    sueltos = []
    for r in rest:
        if r in precios:
            mem += r; sueltos.append((r, "membresía"))
        else:
            pro += r
    return mem, pro, sueltos


def conciliar(libreta, sistema, comprobantes=(), dudas=(), notas_lectura=()):
    """-> {mem_efectivo, mem_electronico, mer_efectivo, mer_electronico, excedente, estado, observaciones}"""
    rojo, amarillo = [], []
    codigos = []                          # motivos del rojo con su código, para que el bot pueda preguntar al autor (aclarar.py)
    notas = []
    amarillo += list(dudas)               # dudas que impiden dar una cifra por buena
    notas += list(notas_lectura)          # dudas de lectura que las demás fotos ya corroboran: solo se anotan

    lineas = libreta["lineas"] if libreta else []
    ml, pl = _suma(lineas, "membresia"), _suma(lineas, "producto")
    me, pe = _suma(lineas, "membresia", True), _suma(lineas, "producto", True)
    escrito = (libreta or {}).get("escrito") or {}
    mem_e, pro_e, total_e = _num(escrito.get("membresias")), _num(escrito.get("productos")), _num(escrito.get("total"))
    suma_lineas = ml + pl
    suma_escrita = mem_e + pro_e if mem_e is not None and pro_e is not None else None
    total_sis = _num(sistema.get("total")) if sistema else None
    morralla = _num(sistema.get("morralla")) if sistema else None

    def _rojo(codigo, texto):
        rojo.append(texto)
        codigos.append({"codigo": codigo, "texto": texto})

    if libreta is None:
        _rojo("falta_libreta", "Falta la foto de la libreta: no se sabe qué parte del cierre son membresías y qué parte productos.")
    if sistema is None:
        _rojo("falta_sistema", "Falta la foto del sistema: se usó la libreta y no se puede calcular el excedente.")

    # --- lo que la libreta escribió contra lo que suman sus líneas (no se corrige en silencio)
    if libreta is not None:
        for clave, valor, suma, nombre in (("membresias", mem_e, ml, "membresías"), ("productos", pro_e, pl, "productos")):
            if valor is not None and abs(valor - suma) > TOL:
                amarillo.append(f"La libreta escribió {nombre} {_m(valor)} pero sus líneas suman {_m(suma)}; revisa si se leyó mal alguna línea.")

    # --- electrónico: el mayor entre marcas y comprobantes; si no hay, lo que la libreta escribió
    marcado = me + pe
    comprob = sum(round(float(c["monto"])) for c in comprobantes)          # los centavos se ignoran
    escrito_el = _num((libreta or {}).get("electronico_escrito")) or 0.0
    electronico = max(marcado, comprob)
    origen_el = "las marcas de la libreta" if marcado >= comprob else "los comprobantes"
    if electronico <= TOL and escrito_el > TOL:
        electronico, origen_el = escrito_el, "lo que la libreta escribió como transferencias"
    elif escrito_el > electronico + TOL:
        amarillo.append(f"La libreta anota {_m(escrito_el)} de transferencias pero solo hay {_m(electronico)} comprobado ({origen_el}); se usó {_m(electronico)}.")
    if comprob > marcado + TOL and marcado > 0:
        notas.append(f"Los comprobantes de pago electrónico ({_m(comprob)}) superan lo marcado en la libreta ({_m(marcado)}); se tomó el mayor, sin sumarlos.")
    extra = max(0.0, electronico - marcado)
    el_mem, el_mer = me, pe
    if extra > TOL:
        if extra < VISITA:
            el_mer += extra
        else:
            el_mem += extra
        amarillo.append(f"Pago electrónico de {_m(extra)} que la libreta no marca línea por línea ({origen_el}); se asignó a "
                        f"{'mercancías' if extra < VISITA else 'membresías'}.")

    # --- cuál es el total del cierre
    ajuste = _num((libreta or {}).get("ajuste_efectivo"))              # faltante (+) o sobrante (−) anotado por escrito
    declarados = [d for d in (total_e, morralla) if d is not None]
    declarado = total_e if total_e is not None else morralla

    def cuadra(total):
        return any(_cerca(d, total - electronico) or (electronico > TOL and _cerca(d, total)) for d in declarados)

    candidatas_libreta = [t for t in (suma_escrita, suma_lineas if lineas else None) if t is not None]
    total, fuente, excedente = None, None, 0.0
    if total_sis is not None:
        total, fuente = total_sis, "sistema"
        sobrante_declarado = None
        if ajuste:
            excedente = -ajuste
            amarillo.append(f"La libreta anota un {'faltante' if ajuste > 0 else 'sobrante'} de {_m(abs(ajuste))}; se registró como excedente de {_m(excedente)}.")
        elif cuadra(total_sis):
            if electronico > TOL and any(_cerca(d, total_sis) and not _cerca(d, total_sis - electronico) for d in declarados):
                notas.append(f"La morralla declarada ({_m(total_sis)}) incluye los {_m(electronico)} de pagos electrónicos: error de captura de la morralla, no excedente.")
        else:
            alterna = next((t for t in candidatas_libreta if abs(t - total_sis) > TOL and cuadra(t)), None)
            if alterna is not None and libreta is not None:
                total, fuente = alterna, "libreta"
                amarillo.append(f"El sistema marca {_m(total_sis)} pero la libreta y lo declarado en caja cuadran en {_m(alterna)}; se registró la libreta "
                                f"(posible venta no capturada en el sistema o cancelada). Revisa la diferencia de {_m(total_sis - alterna)}.")
            elif declarado is not None:
                crudo = declarado - (total_sis - electronico)
                gastos = sum(float(g["monto"]) for g in (libreta or {}).get("gastos_fondo", []))
                if gastos and abs(abs(crudo) - gastos) <= TOL:
                    notas.append(f"La diferencia de {_m(crudo)} entre lo declarado y el efectivo esperado se explica con el gasto del fondo anotado en la libreta "
                                 f"({_m(gastos)}); es un egreso, no excedente.")
                else:
                    excedente = round(crudo, 2)
                    _rojo("excedente", f"Excedente de {_m(excedente)} sin explicar: declarado en caja {_m(declarado)} contra efectivo esperado "
                                f"{_m(total_sis - electronico)} (total {_m(total_sis)} − electrónico {_m(electronico)}).")
            else:
                amarillo.append("No hay efectivo declarado (ni morralla ni total escrito): no se pudo calcular el excedente.")
        # la libreta no cuadra con el sistema ni consigo misma
        if fuente == "sistema" and libreta is not None and candidatas_libreta and not any(_cerca(t, total_sis) for t in candidatas_libreta):
            _rojo("libreta_no_cuadra", f"La libreta suma {_m(candidatas_libreta[0])} (membresías {_m(ml)} + productos {_m(pl)}) y el sistema marca {_m(total_sis)}: "
                        f"diferencia de {_m(total_sis - candidatas_libreta[0])}; se registró el sistema.")
    elif libreta is not None:
        total, fuente = suma_escrita if suma_escrita is not None else suma_lineas, "libreta"

    # --- reparto entre membresías y mercancías
    if total is None:
        total, membresias = 0.0, 0.0
    elif fuente == "sistema":
        renglones = (sistema or {}).get("renglones") or []
        if renglones and _cerca(sum(renglones), total):
            membresias, _, sueltos = clasificar_renglones(renglones, lineas)
            if sueltos:
                amarillo.append("Renglones del sistema que no aparecen en la libreta y se tomaron como membresía por su precio: "
                                + ", ".join(_m(r) for r, _ in sueltos) + ".")
            if libreta is not None and abs(membresias - ml) > TOL:
                amarillo.append(f"El sistema tiene {_m(membresias)} en membresías y la libreta {_m(ml)}; se registró lo del sistema.")
        elif libreta is not None:
            membresias = ml
            if membresias > total + TOL:
                _rojo("membresias_superan", f"Las membresías de la libreta ({_m(ml)}) superan el total del sistema ({_m(total)}).")
                membresias = total
        else:
            membresias = total
    else:
        membresias = mem_e if (mem_e is not None and suma_escrita is not None and _cerca(suma_escrita, total)) else min(ml, total)
    mercancias = total - membresias
    el_mem, el_mer = min(el_mem, membresias), min(el_mer, mercancias)

    estado = "rojo" if rojo else "amarillo" if amarillo else "verde"
    return {"mem_efectivo": round(membresias - el_mem, 2), "mem_electronico": round(el_mem, 2),
            "mer_efectivo": round(mercancias - el_mer, 2), "mer_electronico": round(el_mer, 2),
            "excedente": excedente, "estado": estado, "observaciones": " ".join(rojo + amarillo + notas), "motivos_rojo": codigos}
