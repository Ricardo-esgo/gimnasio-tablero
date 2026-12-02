"""Carga inicial: pasa tu libro de Excel a la base SQLite con el esquema nuevo (una sola vez).

    python importar.py /ruta/Data_Base.xlsx /ruta/kpis.db [--reemplazar]

Reglas de la conversión (todas quedan en el informe que imprime):
  - Detalle Ingresos: las filas del mismo (fecha, turno) se juntan en UN cierre.
      membrecias y consultas -> mem_efectivo / mem_electronico
      mercancias             -> mer_efectivo / mer_electronico
      cualquier otro tipo (excedente) -> excedente (suma de su Total)
    Personal = el que más filas tiene en ese cierre. Columna1 y Columna2 se descartan.
  - El total ya no se copia: lo calcula la base (membresías + mercancías + excedente). Si en el Excel un Total no
    cuadraba con Efectivo + Electrónico, el informe lo lista.
  - Todo lo importado entra como revisado = 1 (es histórico y ya lo validaste).
  - Detalle Egresos: tal cual, celdas vacías = 0, revisado = 1.
  - Metas: periodo, meta ingresos, meta socios, notas y lectura.
  - Usuarios: Ricardo = admin, los demás = user; todos activos si traen contraseña (SHA-256) válida.
No modifica el Excel. Si la base ya tiene datos, se niega salvo que pases --reemplazar (que primero respalda).

Dos formatos de Excel (se detecta solo cuál es, por los nombres de las hojas):
  - FORMATO RESPALDO (el de arranque en adelante): el mismo libro que genera el respaldo diario, una hoja por tabla de la base
    (ingresos, egresos, metas, usuarios, gastos_recurrentes, pagos_automaticos, ajustes, bitacora, historial) con los mismos nombres de columna.
    Se carga todo tal cual, con sus id, revisado, estado, nómina de los usuarios, etc. Las columnas que la base calcula (total) se ignoran;
    una columna o una hoja que falte (un respaldo de una versión anterior) se deja con sus valores por omisión; una columna que sobre se ignora
    y queda anotada en el informe. Es todo o nada: si una fila no cumple las reglas de la base, no se carga nada y el error dice hoja y fila.
  - FORMATO ANTERIOR (hojas «Detalle Ingresos», «Detalle Egresos», «Metas» y «Usuarios»): la conversión que se describe arriba.
"""
import collections
import datetime
import os
import sqlite3
import sys

import bd as BD
import lector_excel as LE

PERFIL_ADMIN = ("ricardo",)


def _montos(fila, cols):
    """(efectivo, electrónico, total_excel) de una fila del Excel."""
    efe, ele = LE._forma_pago(fila, cols)
    total = LE._monto(fila, cols)
    return efe, ele, total


def leer_ingresos(wb):
    filas = LE._filas(wb, LE.HOJA_INGRESOS)
    inicio, cols = LE._encabezados(filas, ["fecha", "tipo"])
    cierres = collections.OrderedDict()
    descartadas = 0
    for fila in filas[inicio + 1:]:
        f = LE._fecha(LE._celda(fila, cols, "fecha"))
        if f is None:
            descartadas += 1 if any(v is not None for v in fila[:9]) else 0
            continue
        turno = LE._turno(LE._celda(fila, cols, "turno"))
        c = cierres.setdefault((f.isoformat(), turno), {
            "personal": collections.Counter(), "mem_efectivo": 0.0, "mem_electronico": 0.0,
            "mer_efectivo": 0.0, "mer_electronico": 0.0, "excedente": 0.0, "descuadres": []})
        persona = " ".join(str(LE._celda(fila, cols, "personal") or "").split())
        if persona:
            c["personal"][persona] += 1
        clave = LE._TIPO_INGRESO.get(LE._norm(LE._celda(fila, cols, "tipo")), "excedente")
        efe, ele, total = _montos(fila, cols)
        if clave in ("membresias", "consultas"):
            c["mem_efectivo"] += efe
            c["mem_electronico"] += ele
            dif = round(total - (efe + ele), 2)
        elif clave == "mercancias":
            c["mer_efectivo"] += efe
            c["mer_electronico"] += ele
            dif = round(total - (efe + ele), 2)
        else:
            c["excedente"] += total
            dif = 0.0
        if dif:
            c["descuadres"].append(dif)
    return cierres, descartadas


def leer_egresos(wb):
    filas = LE._filas(wb, LE.HOJA_EGRESOS)
    inicio, cols = LE._encabezados(filas, ["fecha", "tipo"])
    salida, descartadas = [], 0
    for fila in filas[inicio + 1:]:
        f = LE._fecha(LE._celda(fila, cols, "fecha"))
        if f is None:
            descartadas += 1 if any(v is not None for v in fila[:7]) else 0
            continue
        efe, ele = LE._forma_pago(fila, cols)
        tipo = " ".join(str(LE._celda(fila, cols, "tipo") or "").split()) or "Sin categoría"
        salida.append((f.isoformat(), " ".join(str(LE._celda(fila, cols, "personal") or "").split()) or "Sin nombre",
                       tipo, " ".join(str(LE._celda(fila, cols, "concepto") or "").split()), round(efe, 2), round(ele, 2)))
    return salida, descartadas


def leer_metas(wb):
    filas = LE._filas(wb, LE.HOJA_METAS)
    inicio, cols = LE._encabezados(filas, ["periodo", "meta ingresos", "meta socios"])
    por_id = collections.OrderedDict()
    for fila in filas[inicio + 1:]:
        pid = LE._periodo(LE._celda(fila, cols, "periodo"))
        if pid is None:
            continue
        ing = LE._numero(LE._celda(fila, cols, "meta ingresos"))
        soc = LE._numero(LE._celda(fila, cols, "meta socios"))
        notas = LE._celda(fila, cols, "notas")
        lectura = LE._celda(fila, cols, "lectura")
        por_id[pid] = (pid, ing if ing is not None and ing >= 0 else None, soc if soc is not None and soc >= 0 else None,
                       str(notas).strip() if notas not in (None, "") else None,
                       str(lectura).strip() if lectura not in (None, "") else None)
    return list(por_id.values())


TABLAS_RESPALDO = ("ingresos", "egresos", "metas", "usuarios", "gastos_recurrentes", "ajustes", "pagos_automaticos", "bitacora", "historial")
BORRAR = ("bitacora", "historial", "pagos_automaticos", "gastos_recurrentes", "ajustes", "ingresos", "egresos", "metas", "usuarios")


def es_formato_respaldo(wb):
    nombres = set(wb.sheetnames)
    return {"ingresos", "egresos"} <= nombres and LE.HOJA_INGRESOS not in nombres


def _valor(v, tipo):
    """Celda de Excel -> valor para SQLite. Las fechas de Excel vuelven a ser texto AAAA-MM-DD (DATE) o AAAA-MM-DD HH:MM:SS."""
    if v is None or (isinstance(v, str) and v.strip() == ""):
        return None
    if isinstance(v, datetime.datetime):
        return v.date().isoformat() if tipo == "DATE" else v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, datetime.date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer() and tipo in ("INTEGER", "BIT"):
        return int(v)
    if isinstance(v, bool):
        return int(v)
    return v


def importar_respaldo(wb, con, informe):
    """Carga cada hoja en su tabla (la base ya está vacía y dentro de una transacción). Devuelve {tabla: filas}."""
    cargadas = {}
    for tabla in TABLAS_RESPALDO:
        if tabla not in wb.sheetnames:
            continue
        info = con.execute(f'PRAGMA table_xinfo("{tabla}")').fetchall()
        if not info:
            continue
        columnas = {r["name"]: (r["type"] or "").upper() for r in info if r["hidden"] not in (2, 3)}      # 2 y 3 = columnas calculadas
        filas = list(wb[tabla].iter_rows(values_only=True))
        if not filas:
            continue
        cab = [str(c).strip() if c is not None else "" for c in filas[0]]
        usar = [(j, n) for j, n in enumerate(cab) if n in columnas]
        sobran = [n for n in cab if n and n not in columnas and n != "total"]
        if sobran:
            informe["columnas_ignoradas"].append(f"{tabla}: {', '.join(sobran)}")
        n = 0
        for numero, fila in enumerate(filas[1:], start=2):
            pares = [(nombre, _valor(fila[j], columnas[nombre])) for j, nombre in usar if j < len(fila)]
            pares = [(nombre, v) for nombre, v in pares if v is not None]
            if not pares:
                continue
            try:
                con.execute(f'INSERT INTO "{tabla}"({",".join(chr(34) + nombre + chr(34) for nombre, _ in pares)}) VALUES({",".join("?" * len(pares))})',
                            [v for _, v in pares])
            except sqlite3.Error as e:
                raise LE.ErrorExcel(f"Hoja «{tabla}», fila {numero}: {e}")
            n += 1
        cargadas[tabla] = n
    return cargadas


def importar(ruta_excel, ruta_db, reemplazar=False, reloj=None):
    wb = LE.abrir(ruta_excel)
    try:
        if es_formato_respaldo(wb):
            return _importar_respaldo_completo(wb, ruta_db, reemplazar, reloj)
        cierres, desc_ing = leer_ingresos(wb)
        egresos, desc_egr = leer_egresos(wb)
        metas = leer_metas(wb)
        usuarios = LE.usuarios(wb)
    finally:
        wb.close()

    BD.iniciar(ruta_db)
    con = BD.conectar(ruta_db)
    informe = {"cierres": 0, "cierres_en_cero": [], "descuadres": [], "egresos": 0, "metas": len(metas), "usuarios": [],
               "filas_ingresos_sin_fecha": desc_ing, "filas_egresos_sin_fecha": desc_egr, "respaldo": None}
    try:
        hay = con.execute("SELECT (SELECT COUNT(*) FROM ingresos)+(SELECT COUNT(*) FROM egresos)").fetchone()[0]
        if hay:
            if not reemplazar:
                raise SystemExit("La base ya tiene datos. Si quieres cargar de nuevo desde el Excel usa --reemplazar (hace respaldo antes).")
            informe["respaldo"] = BD.respaldar(ruta_db, os.path.join(os.path.dirname(os.path.abspath(ruta_db)), "respaldos"), reloj=reloj)
        con.execute("BEGIN IMMEDIATE")
        try:
            for t in BORRAR:
                con.execute(f"DELETE FROM {t}")
            con.execute("DELETE FROM sqlite_sequence WHERE name IN ('ingresos','egresos','bitacora','historial','gastos_recurrentes')")
            for (fecha, turno), c in sorted(cierres.items()):
                vals = [round(c[k], 2) for k in ("mem_efectivo", "mem_electronico", "mer_efectivo", "mer_electronico", "excedente")]
                if round(sum(vals), 2) == 0:
                    informe["cierres_en_cero"].append(f"{fecha} {turno}")
                    continue
                personal = c["personal"].most_common(1)[0][0] if c["personal"] else "Sin nombre"
                con.execute("INSERT INTO ingresos(fecha,turno,personal,mem_efectivo,mem_electronico,mer_efectivo,mer_electronico,excedente,revisado)"
                            " VALUES(?,?,?,?,?,?,?,?,1)", [fecha, turno, personal] + vals)
                informe["cierres"] += 1
                if c["descuadres"]:
                    informe["descuadres"].append({"fecha": fecha, "turno": turno, "diferencia": round(sum(c["descuadres"]), 2)})
            for fecha, personal, tipo, concepto, efe, ele in egresos:
                con.execute("INSERT INTO egresos(fecha,personal,tipo,concepto,efectivo,electronico,revisado) VALUES(?,?,?,?,?,?,1)",
                            (fecha, personal, tipo, concepto, efe, ele))
                informe["egresos"] += 1
            con.executemany("INSERT INTO metas(periodo,meta_ingresos,meta_socios,notas,lectura) VALUES(?,?,?,?,?)", metas)
            for _, (nombre, huella) in sorted(usuarios.items()):
                valido = len(huella) == 64 and all(ch in "0123456789abcdef" for ch in huella)
                perfil = "admin" if nombre.lower() in PERFIL_ADMIN else "user"
                con.execute('INSERT INTO usuarios("user","pass",perfil,activo) VALUES(?,?,?,?)',
                            (nombre, huella if valido else "", perfil, 1 if valido else 0))
                informe["usuarios"].append(f"{nombre} ({perfil}{'' if valido else ', INACTIVO: sin contraseña válida'})")
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
    finally:
        con.close()
    return informe


def _importar_respaldo_completo(wb, ruta_db, reemplazar, reloj):
    BD.iniciar(ruta_db)
    con = BD.conectar(ruta_db)
    informe = {"formato": "respaldo", "tablas": {}, "columnas_ignoradas": [], "respaldo": None}
    try:
        hay = con.execute("SELECT (SELECT COUNT(*) FROM ingresos)+(SELECT COUNT(*) FROM egresos)").fetchone()[0]
        if hay:
            if not reemplazar:
                raise SystemExit("La base ya tiene datos. Si quieres cargar de nuevo desde el Excel usa --reemplazar (hace respaldo antes).")
            informe["respaldo"] = BD.respaldar(ruta_db, os.path.join(os.path.dirname(os.path.abspath(ruta_db)), "respaldos"), reloj=reloj)
        con.execute("BEGIN IMMEDIATE")
        try:
            for t in BORRAR:
                con.execute(f"DELETE FROM {t}")
            con.execute("DELETE FROM sqlite_sequence")
            informe["tablas"] = importar_respaldo(wb, con, informe)
            con.execute("COMMIT")
        except BaseException:
            con.execute("ROLLBACK")
            raise
        informe["usuarios"] = [f"{r['user']} ({r['perfil']}{'' if r['activo'] else ', INACTIVO'})"
                               for r in con.execute('SELECT "user", perfil, activo FROM usuarios ORDER BY "user"')]
    finally:
        con.close()
    return informe


def imprimir(inf):
    if inf.get("formato") == "respaldo":
        print("Excel en formato de respaldo. Filas cargadas por tabla: " + ", ".join(f"{t} {n}" for t, n in inf["tablas"].items()))
        print("Usuarios:", ", ".join(inf["usuarios"]) or "ninguno")
        for c in inf["columnas_ignoradas"]:
            print("Columnas que la base no tiene (ignoradas) ->", c)
        if inf["respaldo"]:
            print("Respaldo previo:", inf["respaldo"])
        return
    print(f"Cierres importados: {inf['cierres']}   Egresos: {inf['egresos']}   Metas: {inf['metas']}")
    print("Usuarios:", ", ".join(inf["usuarios"]) or "ninguno")
    if inf["cierres_en_cero"]:
        print(f"Cierres omitidos por sumar 0 ({len(inf['cierres_en_cero'])}):", ", ".join(inf["cierres_en_cero"]))
    if inf["descuadres"]:
        print("Cierres cuyo Total en el Excel no cuadraba con Efectivo + Electrónico (ahora el total se calcula):")
        for d in inf["descuadres"]:
            print(f"   {d['fecha']} {d['turno']}: el Excel traía {d['diferencia']:+.2f} de diferencia")
    if inf["filas_ingresos_sin_fecha"] or inf["filas_egresos_sin_fecha"]:
        print(f"Filas con datos pero sin fecha válida (ignoradas): ingresos {inf['filas_ingresos_sin_fecha']}, egresos {inf['filas_egresos_sin_fecha']}")
    if inf["respaldo"]:
        print("Respaldo previo:", inf["respaldo"])


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 2:
        raise SystemExit(__doc__)
    imprimir(importar(args[0], args[1], "--reemplazar" in sys.argv))
