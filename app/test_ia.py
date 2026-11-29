import datetime
import json
import os
import subprocess
import tempfile
import unittest
import zoneinfo

from lector_ia import conciliar as CC
from lector_ia import contrato as CO
from lector_ia import proceso as PR
from lector_ia.ejecutor import ClaudeCLI, ErrorLectura
from lector_tg import almacen as AL
from lector_tg import grupos as GR

ZONA = zoneinfo.ZoneInfo("America/Mexico_City")


def linea(monto, cat, el=False, det=""):
    return {"monto": monto, "detalle": det, "categoria": cat, "electronico": el, "marca": "transf" if el else ""}


def libreta(lineas, escrito=None, gastos=(), foto="l.jpg", fecha=None):
    return {"foto": foto, "fecha": fecha, "fondo": 600, "lineas": lineas, "escrito": escrito or {"productos": None, "membresias": None, "total": None},
            "gastos_fondo": [{"monto": g, "concepto": "agua"} for g in gastos], "adeudos": []}


def sistema(total, morralla, foto="s.jpg", fecha=None):
    return {"foto": foto, "fecha": fecha, "total": total, "morralla": morralla}


# el caso R03: 6 membresías de 110 (una electrónica), productos 30+4+4+15+8+25 (20 electrónicos), morralla 716, sistema 766
R03 = libreta([linea(110, "membresia")] * 5 + [linea(110, "membresia", True)] +
              [linea(30, "producto"), linea(4, "producto"), linea(4, "producto"), linea(15, "producto"), linea(8, "producto"), linea(25, "producto"), linea(20, "producto", True)])


class Conciliar(unittest.TestCase):
    def test_r03(self):
        r = CC.conciliar(R03, sistema(766, 716))
        self.assertEqual((r["mem_efectivo"], r["mem_electronico"]), (550, 110))
        self.assertEqual((r["mer_efectivo"], r["mer_electronico"], r["excedente"]), (86, 20, 80))
        self.assertEqual(r["estado"], "rojo")                                  # excedente sin explicar
        self.assertIn("Excedente", r["observaciones"])

    def test_cuadra_todo_es_verde(self):
        lib = libreta([linea(110, "membresia"), linea(110, "membresia", True), linea(30, "producto")], {"productos": 30, "membresias": 220, "total": 250})
        r = CC.conciliar(lib, sistema(250, 140))
        self.assertEqual(r["estado"], "verde")
        self.assertEqual((r["mem_efectivo"], r["mem_electronico"], r["mer_efectivo"], r["mer_electronico"], r["excedente"]), (110, 110, 30, 0, 0))

    def test_gasto_del_fondo_explica_la_diferencia(self):
        lib = libreta([linea(110, "membresia"), linea(30, "producto")], gastos=[30])
        r = CC.conciliar(lib, sistema(140, 110))
        self.assertEqual(r["excedente"], 0)
        self.assertEqual(r["estado"], "verde")
        self.assertIn("gasto del fondo", r["observaciones"])

    def test_voucher_mayor_que_lo_marcado_va_a_membresias(self):
        lib = libreta([linea(110, "membresia"), linea(110, "membresia")])
        comp = [{"monto": 110.40}, {"monto": 110.0}]
        r = CC.conciliar(lib, sistema(220, 0), comp)
        self.assertEqual((r["mem_electronico"], r["mem_efectivo"]), (220, 0))
        self.assertEqual(r["estado"], "amarillo")

    def test_sin_libreta_o_sin_sistema_es_rojo(self):
        self.assertEqual(CC.conciliar(None, sistema(100, 100))["estado"], "rojo")
        r = CC.conciliar(libreta([linea(110, "membresia")]), None)
        self.assertEqual(r["estado"], "rojo")
        self.assertEqual(r["mem_efectivo"], 110)

    def test_libreta_y_sistema_no_coinciden(self):
        r = CC.conciliar(libreta([linea(110, "membresia")]), sistema(200, 200))
        self.assertEqual(r["estado"], "rojo")
        self.assertEqual(r["mer_efectivo"], 90)                                # la diferencia queda en mercancías

    def test_linea_mal_leida_pero_cifras_cuadran_es_amarillo(self):
        # caso real 2-nov V: la libreta escribió productos 99 y membresías 100 (= sistema 199); una línea se leyó mal y suma 116
        lib = libreta([linea(50, "membresia"), linea(50, "membresia"), linea(30, "producto"), linea(21, "producto"), linea(8, "producto"),
                       linea(27, "producto"), linea(30, "producto")], {"productos": 99, "membresias": 100, "total": 199})
        r = CC.conciliar(lib, sistema(199, 199))
        self.assertEqual(r["estado"], "amarillo")
        self.assertEqual((r["mem_efectivo"], r["mer_efectivo"], r["excedente"]), (100, 99, 0))
        self.assertEqual(r["observaciones"].count("suman 116"), 1)

    def test_no_cuadra_ni_con_lo_escrito_sigue_rojo(self):
        lib = libreta([linea(110, "membresia"), linea(30, "producto")], {"productos": 30, "membresias": 110, "total": 140})
        self.assertEqual(CC.conciliar(lib, sistema(200, 200))["estado"], "rojo")

    def test_escrito_distinto_a_la_suma_avisa(self):
        r = CC.conciliar(libreta([linea(110, "membresia")], {"productos": None, "membresias": 120, "total": 120}), sistema(110, 110))
        self.assertEqual(r["estado"], "amarillo")


def crudo_ok():
    return {"fotos": [{"foto": "a.jpg", "tipo": "libreta"}, {"foto": "b.jpg", "tipo": "sistema"}, {"foto": "c.jpg", "tipo": "sistema", "duplicada_de": "b.jpg"}],
            "libretas": [{"foto": "a.jpg", "fecha": "2026-11-03", "fondo": 600, "lineas": [{"monto": "$110", "detalle": "Juan", "categoria": "membresia"},
                                                                                             {"monto": -15, "categoria": "producto", "electronico": True, "marca": "transf"}]}],
            "sistemas": [{"foto": "b.jpg", "total": "125", "morralla": 110}, {"foto": "c.jpg", "total": 125}],
            "comprobantes": [], "gastos": [], "dudas": ["borroso"]}


class Contrato(unittest.TestCase):
    def test_valida_y_normaliza(self):
        lec, err = CO.validar(crudo_ok(), ["a.jpg", "b.jpg", "c.jpg"])
        self.assertEqual(err, [])
        self.assertEqual(len(lec["sistemas"]), 1)                              # la duplicada se descarta
        self.assertEqual(lec["libretas"][0]["lineas"][1]["monto"], 15)         # monto en positivo
        self.assertEqual(lec["libretas"][0]["lineas"][0]["monto"], 110)
        self.assertEqual(lec["sistemas"][0]["total"], 125)

    def test_errores(self):
        c = crudo_ok()
        c["libretas"][0]["lineas"][0]["categoria"] = "otra"
        c["libretas"][0]["fecha"] = "3/11/26"
        _, err = CO.validar(c, ["a.jpg", "b.jpg", "c.jpg"])
        self.assertEqual(len(err), 2)
        _, err = CO.validar(crudo_ok(), ["a.jpg", "b.jpg", "c.jpg", "d.jpg"])
        self.assertTrue(any("sin clasificar" in e for e in err))
        self.assertTrue(CO.validar([], [])[1])

    def test_formato_raro_no_tumba_la_validacion(self):
        c = crudo_ok()
        c["sistemas"][0]["renglones"] = 6                       # caso real: un número en lugar de la lista
        lec, err = CO.validar(c, ["a.jpg", "b.jpg", "c.jpg"])
        self.assertEqual(err, [])
        self.assertEqual(lec["sistemas"][0]["renglones"], [])
        c = crudo_ok()
        c["libretas"] = [5]                                      # basura total: error, no excepción
        lec, err = CO.validar(c, ["a.jpg", "b.jpg", "c.jpg"])
        self.assertIsNone(lec)
        self.assertTrue(err)

    def test_dudas_se_acotan(self):
        c = crudo_ok()
        c["dudas"] = ["x" * 500] + [f"duda {i}" for i in range(10)]
        lec, err = CO.validar(c, ["a.jpg", "b.jpg", "c.jpg"])
        self.assertEqual(len(lec["dudas"]), CO.MAX_DUDAS)
        self.assertLessEqual(len(lec["dudas"][0]), CO.MAX_DUDA_CARACTERES)

    def test_extraer_json(self):
        self.assertEqual(CO.extraer_json('Claro:\n```json\n{"a": 1}\n```'), {"a": 1})
        self.assertIsNone(CO.extraer_json("no hay"))
        self.assertIsNone(CO.extraer_json("{roto"))

    def test_prompt_lista_fotos_y_mensajes(self):
        p = CO.construir_prompt([("a.jpg", "/x/a.jpg")], [{"autor": "Jeremy", "hora": "22:10", "texto": "cierre"}, {"autor": "J", "hora": "22:11", "texto": ""}])
        self.assertIn("a.jpg: /x/a.jpg", p)
        self.assertIn("22:10 Jeremy: cierre", p)


class Ejecutor(unittest.TestCase):
    def falso(self, respuestas):
        llamadas = []

        def correr(orden, **kw):
            llamadas.append(orden)
            r = respuestas.pop(0)
            if isinstance(r, Exception):
                raise r
            return subprocess.CompletedProcess(orden, r[0], r[1], r[2] if len(r) > 2 else "")
        return correr, llamadas

    def sobre(self, texto):
        return json.dumps({"type": "result", "is_error": False, "result": texto})

    def test_lee_a_la_primera(self):
        correr, llamadas = self.falso([(0, self.sobre("```json\n" + json.dumps(crudo_ok()) + "\n```"))])
        lec = ClaudeCLI(correr=correr, dormir=lambda s: None, modelo="sonnet").leer([("a.jpg", "/f/a.jpg"), ("b.jpg", "/f/b.jpg"), ("c.jpg", "/f/c.jpg")], [])
        self.assertEqual(lec["sistemas"][0]["total"], 125)
        orden = llamadas[0]
        self.assertEqual(orden[:2], ["claude", "-p"])
        self.assertIn("--add-dir", orden)
        self.assertIn("sonnet", orden)

    def test_reintenta_si_no_es_json(self):
        correr, llamadas = self.falso([(0, self.sobre("no sé")), (0, self.sobre(json.dumps(crudo_ok())))])
        ClaudeCLI(correr=correr, dormir=lambda s: None).leer([("a.jpg", "/f/a.jpg"), ("b.jpg", "/f/b.jpg"), ("c.jpg", "/f/c.jpg")], [])
        self.assertEqual(len(llamadas), 2)
        self.assertIn("NO SIRVIÓ", llamadas[1][2])

    def test_falla_tras_los_intentos(self):
        correr, _ = self.falso([(1, "", "boom")] * 3)
        with self.assertRaises(ErrorLectura):
            ClaudeCLI(correr=correr, dormir=lambda s: None).leer([("a.jpg", "/f/a.jpg")], [])

    def test_tiempo_agotado_se_reintenta(self):
        correr, llamadas = self.falso([subprocess.TimeoutExpired("claude", 1), (0, self.sobre(json.dumps(crudo_ok())))])
        ClaudeCLI(correr=correr, dormir=lambda s: None).leer([("a.jpg", "/f/a.jpg"), ("b.jpg", "/f/b.jpg"), ("c.jpg", "/f/c.jpg")], [])
        self.assertEqual(len(llamadas), 2)


class Reglas:
    """Lo mínimo de grupos.Reglas que usa el proceso."""
    zona = ZONA

    def __init__(self, turno="M"):
        self._t = turno

    def turno(self, grupo):
        return self._t, "persona"


class LecturaFalsa:
    def __init__(self, lectura):
        self.lectura, self.llamadas = lectura, 0

    def leer(self, fotos, mensajes):
        self.llamadas += 1
        return self.lectura


def lectura_r03(fecha_pantalla=None, fecha_libreta=None):
    crudo = {"fotos": [{"foto": "l.jpg", "tipo": "libreta"}, {"foto": "s.jpg", "tipo": "sistema"}],
             "libretas": [{"foto": "l.jpg", "fecha": fecha_libreta, "fondo": 600, "lineas": [dict(l, monto=l["monto"]) for l in R03["lineas"]]}],
             "sistemas": [{"foto": "s.jpg", "fecha": fecha_pantalla, "total": 766, "morralla": 716}], "comprobantes": [], "gastos": [], "dudas": []}
    lec, err = CO.validar(crudo, ["l.jpg", "s.jpg"])
    assert not err, err
    return lec


class Proceso(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.al = AL.Almacen(self.tmp.name)
        for n, hora in ((1, "04:10:00"), (2, "04:10:20")):
            ruta = os.path.join(self.al.raiz_fotos, f"{'l' if n == 1 else 's'}.jpg")
            with open(ruta, "wb") as f:
                f.write(b"x")
            self.al.guardar_nuevo({"chat_id": -1, "message_id": n, "grupo": "cierres", "update_id": n, "enviado_utc": f"2026-11-04T{hora}Z",
                                   "enviado_local": "", "usuario_id": 7, "usuario": "Jeremy Pérez", "username": None, "texto": "", "adjunto": "photo",
                                   "file_id": f"f{n}", "foto": os.path.join("fotos", os.path.basename(ruta)), "foto_error": None})
        filas = self.al.con.execute("SELECT * FROM mensajes").fetchall()
        self.grupo = GR.agrupar(filas)[0]

    def test_cierre_completo(self):
        ej = LecturaFalsa(lectura_r03(fecha_pantalla="2026-11-03"))
        r = PR.procesar_reporte(self.grupo, self.al, Reglas("M"), ej, cache=os.path.join(self.tmp.name, "c"))
        self.assertEqual(r["tipo"], "cierre")
        reg = r["cierres"][0]["registro"]
        self.assertEqual((reg["fecha"], reg["turno"], reg["personal"], reg["tabla"]), ("2026-11-03", "M", "Jeremy", "ingresos"))
        self.assertEqual((reg["mem_efectivo"], reg["mem_electronico"], reg["excedente"]), (550, 110, 80))
        self.assertEqual(reg["estado"], "rojo")
        self.assertTrue(reg["id_origen"].startswith("tg:"))

    def test_cache_evita_volver_a_leer_y_el_id_es_estable(self):
        cache = os.path.join(self.tmp.name, "c")
        ej = LecturaFalsa(lectura_r03(fecha_pantalla="2026-11-03"))
        r1 = PR.procesar_reporte(self.grupo, self.al, Reglas("M"), ej, cache=cache)
        r2 = PR.procesar_reporte(self.grupo, self.al, Reglas("M"), None, cache=cache)          # sin ejecutor: sale de la caché
        self.assertEqual(ej.llamadas, 1)
        self.assertEqual(r1["cierres"][0]["registro"]["id_origen"], r2["cierres"][0]["registro"]["id_origen"])

    def test_sin_lectura_guardada(self):
        r = PR.procesar_reporte(self.grupo, self.al, Reglas("M"), None, cache=os.path.join(self.tmp.name, "c"))
        self.assertEqual(r["tipo"], "sin_lectura")

    def test_sin_fecha_usa_la_de_llegada_y_queda_amarillo_o_peor(self):
        r = PR.procesar_reporte(self.grupo, self.al, Reglas("M"), LecturaFalsa(lectura_r03()), cache=None)
        c = r["cierres"][0]
        self.assertEqual(c["registro"]["fecha"], "2026-11-03")                 # 04:10 UTC = 22:10 del 3-nov en CDMX
        self.assertEqual(c["origen_fecha"], "recepcion")

    def test_repetido_con_mismo_monto_se_rechaza(self):
        ej = LecturaFalsa(lectura_r03(fecha_pantalla="2026-11-03"))
        r = PR.procesar_reporte(self.grupo, self.al, Reglas("M"), ej, existentes=[("2026-11-03", "M", 766.0)], cache=None)
        self.assertEqual(r["cierres"][0]["estado_final"], "rechazado")

    def test_repetido_con_otro_monto_va_en_rojo(self):
        ej = LecturaFalsa(lectura_r03(fecha_pantalla="2026-11-03"))
        r = PR.procesar_reporte(self.grupo, self.al, Reglas("M"), ej, existentes=[("2026-11-03", "M", 500.0)], cache=None)
        c = r["cierres"][0]
        self.assertEqual(c["estado_final"], "rojo")
        self.assertIn("repetido", c["registro"]["observaciones"])

    def test_foto_que_no_es_cierre(self):
        lec = {"fotos": [], "libretas": [], "sistemas": [], "comprobantes": [{"foto": "l.jpg", "tipo": "spei", "monto": 110.0, "fecha": None, "detalle": ""}],
               "gastos": [], "dudas": []}
        r = PR.procesar_reporte(self.grupo, self.al, Reglas("M"), LecturaFalsa(lec), cache=None)
        self.assertEqual((r["tipo"], r["cierres"]), ("comprobantes", []))


class Comparacion(unittest.TestCase):
    def test_referencia_y_comparar(self):
        import openpyxl
        from lector_ia import __main__ as M
        with tempfile.TemporaryDirectory() as d:
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Detalle Ingresos"
            for _ in range(3):
                ws.append([None])
            dia = datetime.datetime(2026, 11, 3)
            ws.append([dia, "M", "x", "membrecias", 550, 110])
            ws.append([dia, "M", "x", "mercancias", 86, 20])
            ws.append([dia, "M", "x", "excedente", 80, 0])
            ws.append([dia, "V", "x", "membrecias", 100, 0])
            ws.append([datetime.datetime(2026, 10, 1), "M", "x", "membrecias", 1, 0])
            ruta = os.path.join(d, "b.xlsx")
            wb.save(ruta)
            ref = M.referencia(ruta, "2026-11")
        self.assertEqual(ref[("2026-11-03", "M")], {"mem_efectivo": 550, "mem_electronico": 110, "mer_efectivo": 86, "mer_electronico": 20, "excedente": 80})
        self.assertEqual(len(ref), 2)
        reg = {"fecha": "2026-11-03", "turno": "M", "mem_efectivo": 550, "mem_electronico": 110, "mer_efectivo": 86, "mer_electronico": 20, "excedente": 80, "estado": "rojo"}
        res = [{"reporte": 1, "cierres": [{"estado_final": "rojo", "registro": reg}, {"estado_final": "rechazado", "registro": reg}]}]
        filas, resumen, faltan = M.comparar(res, ref)
        self.assertEqual(resumen["coincide"], 1)
        self.assertEqual(faltan, [("2026-11-03", "V")])
        corrido = dict(reg, fecha="2026-11-02")                                  # mismas cifras, un día ANTES que lo capturado
        filas, resumen, faltan = M.comparar([{"reporte": 2, "cierres": [{"estado_final": "verde", "registro": corrido}]}], ref)
        self.assertTrue(filas[0]["estado"].startswith("fecha distinta"), filas[0]["estado"])
        self.assertNotIn(("2026-11-03", "M"), faltan)
        res[0]["cierres"][0]["registro"] = dict(reg, mem_efectivo=500)
        filas, resumen, _ = M.comparar(res, ref)
        self.assertEqual(filas[0]["diferencias"], {"mem_efectivo": -50})


if __name__ == "__main__":
    unittest.main()
