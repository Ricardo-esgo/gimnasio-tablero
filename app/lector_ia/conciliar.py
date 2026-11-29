"""Conciliación de un cierre: a partir de lo que Claude LEYÓ (libreta, sistema, comprobantes) calcula, con reglas fijas, las cinco cifras del
cierre y su estado. Claude no hace cuentas: solo transcribe. (Reglas del Excel mensual, pasos G e I.)

Cifras del cierre: mem_efectivo, mem_electronico, mer_efectivo, mer_electronico, excedente.

  1. El total del cierre es el del SISTEMA. La libreta dice cuáles renglones son membresías y cuáles productos:
       membresías = suma de las líneas de membresía; mercancías = total del sistema − membresías.
  2. Electrónico: pagos marcados en la libreta (transferencia, tarjeta, terminal). Si los comprobantes (SPEI, terminal) suman MÁS que lo
     marcado, se usa el mayor (nunca se suman) y la diferencia se asigna a membresías, con aviso. Los centavos se ignoran.
  3. Efectivo de cada categoría = su monto − su electrónico.
  4. Excedente = morralla − (total del sistema − electrónico). Si se explica con un gasto del fondo anotado en la libreta (600 − 30 agua),
     no es excedente. Faltante en negativo, sobrante en positivo.
  5. Estado:  verde = todo cuadra · amarillo = el ingreso cuadra pero hay algo por verificar · rojo = no cuadra o falta una foto.
"""

TOL = 1.0          # pesos de diferencia que se toleran al comparar cifras


def _num(x):
    return None if x is None else float(x)


def _suma(lineas, categoria, solo_electronico=False):
    return sum(float(l["monto"]) for l in lineas if l.get("categoria") == categoria and (l.get("electronico") or not solo_electronico))


def _m(x):
    return f"{x:,.0f}" if abs(x - round(x)) < 0.005 else f"{x:,.2f}"


def conciliar(libreta, sistema, comprobantes=(), dudas=()):
    """-> {mem_efectivo, mem_electronico, mer_efectivo, mer_electronico, excedente, estado, observaciones}"""
    rojo, amarillo, notas = [], [], []
    amarillo += list(dudas)

    lineas = libreta["lineas"] if libreta else []
    ml, pl = _suma(lineas, "membresia"), _suma(lineas, "producto")
    me, pe = _suma(lineas, "membresia", True), _suma(lineas, "producto", True)
    escrito = (libreta or {}).get("escrito") or {}

    if libreta is None:
        rojo.append("Falta la foto de la libreta: no se sabe qué parte del cierre son membresías y qué parte productos.")
    if sistema is None:
        rojo.append("Falta la foto del sistema: se usó el total de la libreta y no se puede calcular el excedente.")

    # --- total y reparto por categoría
    if sistema is not None and sistema.get("total") is not None:
        total = float(sistema["total"])
        if libreta is not None:
            membresias = ml
            if membresias > total + TOL:
                rojo.append(f"Las membresías de la libreta ({_m(ml)}) superan el total del sistema ({_m(total)}).")
                membresias = total
            mercancias = total - membresias
            dif = total - (ml + pl)
            productos_escritos = _num(escrito.get("productos"))
            if abs(dif) > TOL and productos_escritos is not None and abs(total - ml - productos_escritos) <= TOL:
                # Las cifras cuadran (membresías de la libreta + productos que ella misma escribió = total del sistema): lo que no
                # coincide son las líneas de productos, casi siempre una letra mal leída. El dinero está bien; solo hay que revisar la lectura.
                amarillo.append(f"Las líneas de productos de la libreta suman {_m(pl)} pero ella escribió {_m(productos_escritos)}, que sí cuadra con el sistema; "
                                f"revisa si se leyó mal alguna línea (el reparto electrónico/efectivo de productos puede variar).")
            elif abs(dif) > TOL:
                rojo.append(f"La libreta suma {_m(ml + pl)} (membresías {_m(ml)} + productos {_m(pl)}) y el sistema marca {_m(total)}: "
                            f"diferencia de {_m(dif)}; se registró el sistema y la diferencia quedó en mercancías.")
        else:
            membresias, mercancias = total, 0.0
    else:
        total = ml + pl
        membresias, mercancias = ml, pl

    # --- lo que la libreta escribió contra lo que suma (no se corrige en silencio)
    if libreta is not None:
        for clave, suma, nombre in (("membresias", ml, "membresías"), ("productos", pl, "productos"), ("total", ml + pl, "total")):
            valor = _num(escrito.get(clave))
            if valor is not None and abs(valor - suma) > TOL and not (clave == "productos" and any("productos de la libreta suman" in a for a in amarillo)):
                amarillo.append(f"La libreta escribió {nombre} {_m(valor)} pero sus líneas suman {_m(suma)}.")

    # --- electrónico
    marcado = me + pe
    comprob = sum(round(float(c["monto"])) for c in comprobantes)          # los centavos se ignoran
    electronico_mem, electronico_mer = me, pe
    if comprob > marcado + TOL:
        extra = comprob - marcado
        electronico_mem += extra
        amarillo.append(f"Los comprobantes de pago electrónico suman {_m(comprob)} y la libreta solo marca {_m(marcado)}; se tomó el mayor "
                        f"y la diferencia ({_m(extra)}) se asignó a membresías.")
    elif comprob and comprob < marcado - TOL:
        notas.append(f"Los comprobantes ({_m(comprob)}) son menos que lo marcado en la libreta ({_m(marcado)}); se usó lo marcado.")
    electronico_mem = min(electronico_mem, membresias)
    electronico_mer = min(electronico_mer, mercancias)
    electronico = electronico_mem + electronico_mer

    # --- excedente
    excedente = 0.0
    morralla = _num(sistema.get("morralla")) if sistema else None
    if sistema is not None and morralla is not None and sistema.get("total") is not None:
        crudo = morralla - (total - electronico)
        gastos = sum(float(g["monto"]) for g in (libreta or {}).get("gastos_fondo", []))
        if abs(crudo) <= TOL:
            pass
        elif gastos and abs(abs(crudo) - gastos) <= TOL:
            notas.append(f"La diferencia de {_m(crudo)} entre la morralla y el efectivo esperado se explica con el gasto del fondo anotado en la libreta "
                         f"({_m(gastos)}); es un egreso, no excedente.")
        else:
            excedente = round(crudo, 2)
            rojo.append(f"Excedente de {_m(excedente)} sin explicar: morralla {_m(morralla)} contra efectivo esperado {_m(total - electronico)} "
                        f"(total {_m(total)} − electrónico {_m(electronico)}).")
    elif sistema is not None:
        amarillo.append("El sistema no trae la morralla: no se pudo calcular el excedente.")

    estado = "rojo" if rojo else "amarillo" if amarillo else "verde"
    return {"mem_efectivo": round(membresias - electronico_mem, 2), "mem_electronico": round(electronico_mem, 2),
            "mer_efectivo": round(mercancias - electronico_mer, 2), "mer_electronico": round(electronico_mer, 2),
            "excedente": excedente, "estado": estado, "observaciones": " ".join(rojo + amarillo + notas)}
