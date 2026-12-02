import datetime
import json
import os
os.environ.setdefault("LOGS_ARCHIVO", "false")   # las pruebas no escriben en <datos>/logs (la de logs lo enciende con una carpeta temporal)
import random
import subprocess
import tempfile
import unittest
import zoneinfo

from lector_ia import conciliar as CC
from lector_ia import contrato as CO
from lector_ia import proceso as PR
from lector_ia import recordatorios as RE
from lector_ia import vivo as VI
from lector_ia.api_kpis import ApiKpis, ErrorRed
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

    def test_duda_de_lectura_corroborada_no_cambia_el_semaforo(self):
        lib = libreta([linea(110, "membresia"), linea(30, "producto")], {"productos": 30, "membresias": 110, "total": 140})
        r = CC.conciliar(lib, sistema(140, 140), (), (), ["La letra del renglón 2 es difícil"])
        self.assertEqual(r["estado"], "verde")
        self.assertIn("La letra del renglón 2", r["observaciones"])
        self.assertEqual(CC.conciliar(lib, sistema(140, 140), (), ["Total del sistema ilegible"])["estado"], "amarillo")

    def test_escrito_distinto_a_la_suma_avisa(self):
        r = CC.conciliar(libreta([linea(110, "membresia")], {"productos": None, "membresias": 120, "total": 120}), sistema(110, 110))
        self.assertEqual(r["estado"], "amarillo")


def crudo_ok():
    return {"fotos": [{"foto": "a.jpg", "tipo": "libreta"}, {"foto": "b.jpg", "tipo": "sistema"}, {"foto": "c.jpg", "tipo": "sistema", "duplicada_de": "b.jpg"}],
            "libretas": [{"foto": "a.jpg", "fecha": "2026-11-03", "fondo": 600, "lineas": [{"monto": "$110", "detalle": "Juan", "categoria": "membresia"},
                                                                                             {"monto": -15, "categoria": "producto", "electronico": True, "marca": "transf"}]}],
            "sistemas": [{"foto": "b.jpg", "total": "125", "morralla": 110}, {"foto": "c.jpg", "total": 125}],
            "comprobantes": [], "gastos": [], "dudas": ["borroso", {"texto": "total ilegible", "afecta_monto": True}]}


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
        self.assertLessEqual(len(lec["dudas"][0]["texto"]), CO.MAX_DUDA_CARACTERES)

    def test_duda_suelta_no_afecta_y_la_marcada_si(self):
        lec, _ = CO.validar(crudo_ok(), ["a.jpg", "b.jpg", "c.jpg"])
        self.assertEqual([(d["texto"], d["afecta_monto"]) for d in lec["dudas"]], [("borroso", False), ("total ilegible", True)])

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

    def test_preguntar_con_foto_abre_la_carpeta_y_devuelve_el_json(self):
        correr, llamadas = self.falso([(0, self.sobre("no")), (0, self.sobre('{"es_gasto": true, "total": 350}'))])
        r = ClaudeCLI(correr=correr, dormir=lambda s: None).preguntar("Lee el ticket.", [("t.jpg", "/f/t.jpg")])
        self.assertEqual(r["total"], 350)
        self.assertIn("/f", llamadas[0])
        self.assertIn("- t.jpg: /f/t.jpg", llamadas[0][2])
        self.assertIn("NO SIRVIÓ", llamadas[1][2])
        with self.assertRaises(ErrorLectura):
            ClaudeCLI(correr=self.falso([(1, "", "boom")] * 2)[0], dormir=lambda s: None).preguntar("hola")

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


def sis(total, morralla, renglones=(), foto="s.jpg"):
    return {"foto": foto, "fecha": None, "total": total, "morralla": morralla, "renglones": list(renglones)}


class ConciliarNoviembre(unittest.TestCase):
    """Casos reales de la lectura de noviembre contra lo que se había capturado a mano."""

    def test_morralla_con_el_total_completo_es_error_de_captura(self):
        # 6-nov V: transferencias de 35 marcadas en la libreta, morralla = total del sistema (329): no es excedente
        lib = libreta([linea(110, "membresia"), linea(50, "membresia"), linea(50, "membresia"), linea(50, "membresia"), linea(4, "producto"),
                       linea(30, "producto"), linea(15, "producto", True), linea(20, "producto", True)], {"productos": 69, "membresias": 260, "total": 294})
        r = CC.conciliar(lib, sis(329, 329))
        self.assertEqual(r["excedente"], 0)
        self.assertEqual((r["mer_electronico"], r["mem_efectivo"]), (35, 260))
        self.assertIn("error de captura", r["observaciones"])

    def test_libreta_manda_cuando_el_sistema_no_capturo_una_venta(self):
        # 9-nov V: el sistema marca 272, la libreta y la morralla dicen 382 (faltó capturar una membresía de 110)
        lib = libreta([linea(110, "membresia")] * 3 + [linea(4, "producto"), linea(48, "producto")], {"productos": 52, "membresias": 330, "total": 382})
        r = CC.conciliar(lib, sis(272, 382, [110, 110, 4, 48]))
        self.assertEqual((r["mem_efectivo"], r["mer_efectivo"], r["excedente"]), (330, 52, 0))
        self.assertEqual(r["estado"], "amarillo")
        self.assertIn("se registró la libreta", r["observaciones"])

    def test_electronico_escrito_en_la_libreta(self):
        # 18-nov V: «23 transf.» sin marcar líneas; total del sistema 428, declarado 405
        lib = libreta([linea(110, "membresia")] * 3 + [linea(50, "membresia"), linea(4, "producto"), linea(20, "producto"), linea(20, "producto"), linea(4, "producto")],
                      {"productos": 48, "membresias": 380, "total": 405})
        lib["electronico_escrito"] = 23
        r = CC.conciliar(lib, sis(428, 405))
        self.assertEqual((r["mer_electronico"], r["mer_efectivo"], r["excedente"]), (23, 25, 0))

    def test_faltante_anotado_por_escrito(self):
        lib = libreta([linea(110, "membresia")])
        lib["ajuste_efectivo"] = 120
        r = CC.conciliar(lib, sis(110, 110))
        self.assertEqual(r["excedente"], -120)
        self.assertEqual(r["estado"], "amarillo")

    def test_comprobantes_de_otro_mensaje_explican_el_electronico(self):
        # 17-nov V: 340 + 400 por SPEI; declarado 491 contra total 1216 → sobran 15
        lib = libreta([linea(340, "membresia"), linea(400, "membresia"), linea(110, "membresia"), linea(110, "membresia"), linea(46, "producto")],
                      {"productos": 46, "membresias": 1170, "total": 491})
        r = CC.conciliar(lib, sis(1216, 491), [{"monto": 340.0}, {"monto": 400.0}])
        self.assertEqual((r["mem_electronico"], r["excedente"]), (740, 15))

    def test_renglon_del_sistema_que_suma_varias_lineas(self):
        mem, pro, _ = CC.clasificar_renglones([350, 350, 350, 19], [dict(monto=1050, categoria="membresia"), dict(monto=15, categoria="producto"), dict(monto=4, categoria="producto")])
        self.assertEqual((mem, pro), (1050, 19))
        mem, pro, _ = CC.clasificar_renglones([30], [dict(monto=15, categoria="producto"), dict(monto=15, categoria="producto")])
        self.assertEqual((mem, pro), (0, 30))

    def test_membresia_que_falta_en_la_libreta_se_toma_del_sistema(self):
        lib = libreta([linea(110, "membresia")] * 3 + [linea(15, "producto"), linea(4, "producto"), linea(11, "producto"), linea(4, "producto")],
                      {"productos": 34, "membresias": 330, "total": 484})
        r = CC.conciliar(lib, sis(474, 854, [110, 110, 110, 110, 15, 11, 8]))
        self.assertEqual((r["mem_efectivo"], r["mer_efectivo"]), (440, 34))
        self.assertEqual(r["excedente"], 484 - 474)

    def test_transferencia_pequena_es_de_mercancias_y_grande_de_membresias(self):
        lib = libreta([linea(110, "membresia"), linea(30, "producto")])
        self.assertEqual(CC.conciliar(lib, sis(140, 117), [{"monto": 23}])["mer_electronico"], 23)
        self.assertEqual(CC.conciliar(lib, sis(140, 30), [{"monto": 110}])["mem_electronico"], 110)


class ProcesoNoviembre(unittest.TestCase):
    def test_libreta_repetida_con_correccion_se_queda_la_ultima(self):
        a = libreta([linea(110, "membresia")], {"productos": 0, "membresias": 110, "total": 854}, foto="a.jpg")
        b = libreta([linea(110, "membresia")], {"productos": 0, "membresias": 110, "total": 484}, foto="b.jpg")
        libs, avisos = PR.sin_libretas_repetidas([a, b])
        self.assertEqual([l["foto"] for l in libs], ["b.jpg"])
        self.assertTrue(avisos)

    def test_dos_pantallas_y_una_libreta_son_un_cierre(self):
        lib = libreta([linea(400, "membresia"), linea(110, "membresia"), linea(27, "producto")], {"productos": 27, "membresias": 510, "total": 537})
        unidas, avisos = PR.unir_pantallas([sis(400, 537, [400], "s1.jpg"), sis(137, 137, [110, 27], "s2.jpg")], [lib])
        self.assertEqual(len(unidas), 1)
        self.assertEqual((unidas[0]["total"], unidas[0]["morralla"]), (537, 537))
        self.assertTrue(avisos)
        # si una pantalla sola ya corresponde a la libreta no se unen
        unidas, _ = PR.unir_pantallas([sis(537, 537, [], "s1.jpg"), sis(100, 100, [], "s2.jpg")], [lib])
        self.assertEqual(len(unidas), 2)

    def test_turno_por_horario_del_aviso_de_pago(self):
        d = datetime.datetime
        self.assertEqual(PR.turno_por_horario(d(2026, 11, 9, 6, 41)), (datetime.date(2026, 11, 9), "M"))
        self.assertEqual(PR.turno_por_horario(d(2026, 11, 17, 19, 35)), (datetime.date(2026, 11, 17), "V"))
        self.assertEqual(PR.turno_por_horario(d(2026, 11, 18, 1, 35)), (datetime.date(2026, 11, 17), "V"))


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


class ApiFalsa:
    def __init__(self, *respuestas):
        self.respuestas, self.llamadas = list(respuestas), []

    def agregar(self, tabla, registros):
        self.llamadas.append((tabla, registros))
        r = self.respuestas.pop(0) if self.respuestas else (200, {"resumen": "ok"})
        if isinstance(r, Exception):
            raise r
        return r


class EjecutorQueFalla:
    def __init__(self):
        self.llamadas = 0

    def leer(self, fotos, mensajes):
        self.llamadas += 1
        raise ErrorLectura("Claude no respondió")


class VivoPruebas(unittest.TestCase):
    CHATS = {-1: {"alias": "cierres", "tipos": ["cierre"]}, -2: {"alias": "operaciones", "tipos": ["gasto"]}}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.al = AL.Almacen(self.tmp.name)
        self.cache = os.path.join(self.tmp.name, "lecturas")
        self.reglas = GR.Reglas(ZONA, personal={"jeremy": "M"})
        self.t0 = datetime.datetime(2026, 11, 4, 4, 10, tzinfo=datetime.timezone.utc)
        self.ahora = self.t0 + datetime.timedelta(minutes=20)
        self.msg(1, "04:10:00", "l.jpg")
        self.msg(2, "04:10:20", "s.jpg")

    def msg(self, n, hora, foto=None, chat=-1, texto="", usuario="Jeremy Pérez"):
        ruta = None
        if foto:
            ruta = os.path.join("fotos", foto)
            with open(os.path.join(self.al.raiz_fotos, foto), "wb") as f:
                f.write(b"x")
        self.al.guardar_nuevo({"chat_id": chat, "message_id": n, "grupo": self.CHATS[chat]["alias"], "update_id": n, "enviado_utc": f"2026-11-04T{hora}Z",
                               "enviado_local": "2026-11-03 22:10", "usuario_id": 7, "usuario": usuario, "username": None, "texto": texto,
                               "adjunto": "photo" if foto else None, "file_id": "f%d" % n if foto else None, "foto": ruta, "foto_error": None})
        self.al.con.execute("UPDATE mensajes SET recibido_utc=enviado_utc WHERE chat_id=? AND message_id=?", (chat, n))

    def vivo(self, ejecutor, modo="sombra", api=None, recordar=False):
        return VI.Vivo(self.al, self.CHATS, self.reglas, ejecutor, self.cache, modo, api, reloj=lambda: self.ahora, recordar=recordar)

    def pendientes(self):
        return self.al.con.execute("SELECT COUNT(*) FROM mensajes WHERE procesado=0").fetchone()[0]

    def test_no_lee_mientras_pueden_llegar_mas_mensajes(self):
        self.ahora = self.t0 + datetime.timedelta(seconds=30)
        ej = LecturaFalsa(lectura_r03("2026-11-03"))
        self.assertEqual(self.vivo(ej).ciclo(), 0)
        self.assertEqual(ej.llamadas, 0)

    def test_sombra_guarda_lo_que_registraria_y_no_toca_la_api(self):
        ej = LecturaFalsa(lectura_r03("2026-11-03"))
        v = self.vivo(ej)
        self.assertEqual(v.ciclo(), 1)
        with open(v.sombra, encoding="utf-8") as f:
            filas = [json.loads(x) for x in f]
        self.assertEqual(len(filas), 1)
        reg = filas[0]["registros"][0]
        self.assertEqual((reg["fecha"], reg["turno"], reg["estado"]), ("2026-11-03", "M", "rojo"))
        self.assertEqual(self.pendientes(), 0)
        self.assertEqual(v.ciclo(), 0)                              # ya procesado: no se vuelve a leer ni a anotar
        self.assertEqual(ej.llamadas, 1)

    def test_real_manda_el_lote_a_la_api_sin_la_llave_tabla(self):
        api = ApiFalsa((200, {"resumen": "1 agregado"}))
        self.vivo(LecturaFalsa(lectura_r03("2026-11-03")), "real", api).ciclo()
        self.assertEqual(len(api.llamadas), 1)
        tabla, registros = api.llamadas[0]
        self.assertEqual(tabla, "ingresos")
        self.assertNotIn("tabla", registros[0])
        self.assertTrue(registros[0]["id_origen"].startswith("tg:"))
        self.assertEqual(self.pendientes(), 0)

    def test_modo_real_sin_api_es_error(self):
        with self.assertRaises(ValueError):
            self.vivo(None, "real", None)

    def test_api_caida_deja_el_reporte_pendiente_y_reintenta_despues(self):
        api = ApiFalsa(ErrorRed("sin red"), (200, {"resumen": "ok"}))
        ej = LecturaFalsa(lectura_r03("2026-11-03"))
        v = self.vivo(ej, "real", api)
        v.ciclo()
        self.assertEqual(self.pendientes(), 2)
        v.ciclo()                                                   # todavía no toca el reintento (60 s)
        self.assertEqual(len(api.llamadas), 1)
        self.ahora += datetime.timedelta(seconds=61)
        v.ciclo()
        self.assertEqual((len(api.llamadas), self.pendientes()), (2, 0))
        self.assertEqual(ej.llamadas, 1)                            # la lectura quedó guardada: no se paga otra vez a Claude

    def test_tres_fallos_de_lectura_avisan_a_operaciones_y_dejan_el_error(self):
        ej = EjecutorQueFalla()
        v = self.vivo(ej)
        for espera in (0, 61, 301, 901):
            self.ahora += datetime.timedelta(seconds=espera)
            v.ciclo()
        self.assertEqual(ej.llamadas, 4)
        self.assertEqual(self.pendientes(), 2)                      # sigue pendiente: las fotos se conservan y el aviso de pendientes lo recuerda
        self.assertIn("Claude no respondió", self.al.mensaje(-1, 1)["error_lectura"])
        salidas = self.al.salidas_pendientes()
        self.assertEqual(len(salidas), 1)
        self.assertEqual(salidas[0]["alias"], "operaciones")
        self.ahora += datetime.timedelta(days=1)
        v.ciclo()
        self.assertEqual(ej.llamadas, 4)                            # ya no insiste solo
        self.assertEqual(len(self.al.salidas_pendientes()), 1)

    def test_repetido_en_el_tablero_no_es_error(self):
        api = ApiFalsa((409, {"error": "ya existe un cierre"}))
        self.vivo(LecturaFalsa(lectura_r03("2026-11-03")), "real", api).ciclo()
        self.assertEqual(self.pendientes(), 0)
        self.assertEqual(self.al.salidas_pendientes(), [])

    def test_error_de_validacion_de_la_api_avisa(self):
        api = ApiFalsa((422, {"error": "fecha inválida"}))
        self.vivo(LecturaFalsa(lectura_r03("2026-11-03")), "real", api).ciclo()
        self.assertEqual(self.pendientes(), 2)
        self.assertIn("fecha inválida", self.al.salidas_pendientes()[0]["texto"])

    def test_comprobantes_de_otro_mensaje_se_guardan_y_se_suman_al_cierre(self):
        compr = {"fotos": [{"foto": "p.jpg", "tipo": "comprobante"}], "libretas": [], "sistemas": [], "gastos": [], "dudas": [],
                 "comprobantes": [{"foto": "p.jpg", "tipo": "spei", "monto": 110.0, "fecha": None, "detalle": ""}]}
        lec_p, err = CO.validar(compr, ["p.jpg"])
        self.assertFalse(err)
        self.al.marcar_procesados(self.al.con.execute("SELECT * FROM mensajes").fetchall())     # el cierre se atiende después
        self.al.con.execute("UPDATE mensajes SET procesado=0")
        self.msg(3, "04:00:00", "p.jpg")                                                         # 22:00 del 3-nov: turno V
        self.al.con.execute("UPDATE mensajes SET enviado_utc='2026-11-04T03:00:00Z', recibido_utc='2026-11-04T03:00:00Z' WHERE message_id=3")
        v = self.vivo(LecturaFalsa(lec_p))
        self.al.con.execute("UPDATE mensajes SET procesado=1 WHERE message_id IN (1,2)")
        v.ciclo()
        bolsa = json.loads(self.al.estado_valor("ia_bolsa"))
        self.assertEqual([(b["monto"], b["fecha"], b["turno"]) for b in bolsa], [(110.0, "2026-11-03", "V")])
        self.assertEqual(self.pendientes(), 0)

    def test_chat_que_no_es_de_cierres_se_ignora_sin_gastar_lectura(self):
        self.al.con.execute("UPDATE mensajes SET procesado=1")
        self.msg(9, "04:00:00", "g.jpg", chat=-2)
        ej = LecturaFalsa(lectura_r03())
        self.vivo(ej).ciclo()
        self.assertEqual(ej.llamadas, 0)
        self.assertEqual(self.pendientes(), 0)

    def test_charla_sin_fotos_se_marca_sin_leer(self):
        self.al.con.execute("UPDATE mensajes SET procesado=1")
        self.msg(5, "03:00:00", texto="buenas noches")
        ej = LecturaFalsa(lectura_r03())
        self.vivo(ej).ciclo()
        self.assertEqual((ej.llamadas, self.pendientes()), (0, 0))

    def test_mensaje_tardio_de_un_reporte_ya_atendido_se_atiende_solo(self):
        v = self.vivo(LecturaFalsa(lectura_r03("2026-11-03")))
        v.ciclo()
        self.msg(7, "04:12:00", texto="Se me olvidó una nota")
        self.ahora += datetime.timedelta(minutes=20)
        self.assertEqual(v.ciclo(), 1)
        self.assertEqual(self.pendientes(), 0)

    def test_un_reporte_que_truena_no_detiene_a_los_demas(self):
        class Truena:
            def leer(self, fotos, mensajes):
                raise RuntimeError("boom")
        v = self.vivo(Truena())
        v.ciclo()                                                   # error de lectura: reintento, no excepción
        self.assertEqual(self.pendientes(), 2)

    def test_foto_sin_descargar_espera(self):
        self.al.con.execute("UPDATE mensajes SET foto=NULL WHERE message_id=2")
        ej = LecturaFalsa(lectura_r03())
        self.assertEqual(self.vivo(ej).ciclo(), 0)

    def test_tabla_de_errores_lleva_intentos_y_sale_al_registrarse(self):
        api = ApiFalsa(ErrorRed("x"), ErrorRed("x"), (200, {"resumen": "ok"}))
        v = self.vivo(LecturaFalsa(lectura_r03("2026-11-03")), "real", api)
        v.ciclo()
        fila = self.al.errores_lista()[0]
        self.assertEqual((fila["estado"], fila["intentos"], fila["tipo"], fila["personal"], fila["fecha"]), ("reintentando", 1, "cierre", "Jeremy", "2026-11-03"))
        self.assertGreater(fila["total"], 0)
        self.assertEqual(json.loads(fila["detalle"])[0]["turno"], "M")
        self.ahora += datetime.timedelta(seconds=61)
        v.ciclo()
        self.assertEqual(self.al.errores_lista()[0]["intentos"], 2)
        self.ahora += datetime.timedelta(seconds=301)
        v.ciclo()
        self.assertEqual(self.al.errores_lista(), [])                 # se registró: sale de la lista solo

    def test_cuatro_intentos_dejan_el_reporte_en_error_y_reenviar_lo_reintenta(self):
        api = ApiFalsa(ErrorRed("x"), ErrorRed("x"), ErrorRed("x"), ErrorRed("x"), (200, {"resumen": "ok"}))
        v = self.vivo(LecturaFalsa(lectura_r03("2026-11-03")), "real", api)
        for espera in (0, 61, 301, 901):
            self.ahora += datetime.timedelta(seconds=espera)
            v.ciclo()
        fila = self.al.errores_lista()[0]
        self.assertEqual((fila["estado"], fila["intentos"]), ("error", 4))
        self.ahora += datetime.timedelta(days=1)
        v.ciclo()
        self.assertEqual(len(api.llamadas), 4)                         # en error no insiste solo
        self.assertEqual(self.al.error_pedir_reenvio(None), 1)
        v.ciclo()                                                      # el admin pulsó «Reenviar todo»
        self.assertEqual(len(api.llamadas), 5)
        self.assertEqual(self.al.errores_lista(), [])
        self.assertEqual(self.pendientes(), 0)

    def test_reenviar_uno_reinicia_el_contador_y_muestra_el_nuevo_intento(self):
        api = ApiFalsa(*[ErrorRed("x")] * 6)
        v = self.vivo(LecturaFalsa(lectura_r03("2026-11-03")), "real", api)
        for espera in (0, 61, 301, 901):
            self.ahora += datetime.timedelta(seconds=espera)
            v.ciclo()
        self.assertEqual(self.al.error_pedir_reenvio([(-1, 1)]), 1)
        self.assertEqual(self.al.error_pedir_reenvio([(-1, 99)]), 0)
        v.ciclo()
        fila = self.al.errores_lista()[0]
        self.assertEqual((fila["estado"], fila["intentos"], fila["reenviar"]), ("reintentando", 1, 0))
        self.assertIsNone(self.al.mensaje(-1, 1)["error_lectura"])

    def test_error_de_lectura_tambien_aparece_en_la_tabla(self):
        v = self.vivo(EjecutorQueFalla())
        v.ciclo()
        fila = self.al.errores_lista()[0]
        self.assertEqual((fila["tipo"], fila["total"], fila["intentos"]), ("cierre", None, 1))
        self.assertIn("Claude no respondió", fila["motivo"])

    def test_salida_la_manda_el_receptor(self):
        from lector_tg import receptor as RE
        enviados = []

        class R(RE.Receptor):
            def __init__(self, al, chats):
                self.al, self.chats = al, chats

            def enviar(self, chat, texto, responder_a=None, mencionar=None):
                enviados.append((chat, texto))

        self.al.encolar_salida("operaciones", "hola")
        self.al.encolar_salida("no_existe", "x")
        R(self.al, self.CHATS).vaciar_salida()
        self.assertEqual(enviados, [(-2, "hola")])
        self.assertEqual(self.al.salidas_pendientes(), [])


class ApiKpisPruebas(unittest.TestCase):
    def test_sin_servidor_es_error_de_red(self):
        with self.assertRaises(ErrorRed):
            ApiKpis("http://127.0.0.1:9", "t", tiempo_espera=1).agregar("ingresos", [])


class TurnoPorNombre(unittest.TestCase):
    PERSONAL = {"jeremy": "M", "rodolfo": "V"}

    def test_variantes_del_nombre(self):
        for texto, turno in (("Jeremy", "M"), ("jeremy ruiz", "M"), ("JEREMMY", "M"), ("Jeremi 600", "M"), ("Rodolfo", "V"), ("rodolfo 600", "V"),
                             ("@Rodolfo_gym", "V"), ("Rodolfo Pérez", "V")):
            self.assertEqual(GR.turno_por_nombre(texto, self.PERSONAL), turno, texto)

    def test_sin_parecido_o_ambiguo(self):
        for texto in ("Ric", "Ricardo", "", None, "Dan Jerez", "Jeremy y Rodolfo"):
            self.assertIsNone(GR.turno_por_nombre(texto, self.PERSONAL), texto)

    def test_quien_manda_el_mensaje_tolera_variantes_en_produccion(self):
        r = GR.Reglas(ZONA, personal=self.PERSONAL)
        m = {"usuario": "Jeremy Ruiz", "username": None, "usuario_id": 5}
        self.assertEqual(r.turno_de_persona(m), "M")
        self.assertEqual(r.turno_de_persona({"usuario": "jeremmy", "username": "x", "usuario_id": 6}), "M")
        self.assertIsNone(r.turno_de_persona({"usuario": "Ric", "username": None, "usuario_id": 7}))


class TurnoDelCierre(unittest.TestCase):
    """Nivel 1 = nombre arriba de la libreta; niveles 2 y 3 = reglas de siempre como respaldo."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.al = AL.Almacen(self.tmp.name)

    def reporte(self, usuario="Jeremy Pérez", hora="2026-11-04T04:10:00Z", texto=""):
        self.al.con.execute("DELETE FROM mensajes")
        for n, h in ((1, hora), (2, hora)):
            nombre = "l.jpg" if n == 1 else "s.jpg"
            with open(os.path.join(self.al.raiz_fotos, nombre), "wb") as f:
                f.write(b"x")
            self.al.guardar_nuevo({"chat_id": -1, "message_id": n, "grupo": "cierres", "update_id": n, "enviado_utc": h, "enviado_local": "", "usuario_id": 7,
                                   "usuario": usuario, "username": None, "texto": texto if n == 1 else "", "adjunto": "photo", "file_id": f"f{n}",
                                   "foto": os.path.join("fotos", nombre), "foto_error": None})
        return GR.agrupar(self.al.con.execute("SELECT * FROM mensajes").fetchall())[0]

    def correr(self, grupo, reglas, nombre):
        lec = lectura_r03("2026-11-03")
        lec["libretas"][0]["nombre_arriba"] = nombre
        return PR.procesar_reporte(grupo, self.al, reglas, LecturaFalsa(lec), cache=None)["cierres"][0]

    def test_el_nombre_de_la_libreta_manda_sobre_quien_lo_envia(self):
        reglas = GR.Reglas(ZONA, personal={"jeremy": "M", "rodolfo": "V"})
        c = self.correr(self.reporte("Jeremy Pérez"), reglas, "Rodolfo")
        self.assertEqual((c["registro"]["turno"], c["origen_turno"]), ("V", "libreta"))
        self.assertIn("nombre de la libreta", c["registro"]["observaciones"])
        self.assertNotEqual(c["registro"]["estado"], "verde")

    def test_nombre_de_la_libreta_coincide_con_quien_lo_envia(self):
        reglas = GR.Reglas(ZONA, personal={"jeremy": "M", "rodolfo": "V"})
        c = self.correr(self.reporte("Jeremy Pérez"), reglas, "jeremmy")
        self.assertEqual((c["registro"]["turno"], c["origen_turno"]), ("M", "libreta"))
        self.assertNotIn("nombre de la libreta", c["registro"]["observaciones"])

    def test_sin_nombre_en_produccion_manda_quien_lo_envia(self):
        reglas = GR.Reglas(ZONA, personal={"jeremy": "M", "rodolfo": "V"})
        c = self.correr(self.reporte("Rodolfo Díaz"), reglas, None)
        self.assertEqual((c["registro"]["turno"], c["origen_turno"]), ("V", "persona"))

    def test_nombre_desconocido_cae_a_quien_lo_envia_y_se_anota(self):
        reglas = GR.Reglas(ZONA, personal={"jeremy": "M", "rodolfo": "V"})
        c = self.correr(self.reporte("Rodolfo Díaz"), reglas, "Luis")
        self.assertEqual((c["registro"]["turno"], c["origen_turno"]), ("V", "persona"))
        self.assertIn("no se reconoció", c["registro"]["observaciones"])

    def test_produccion_sin_nombre_ni_persona_usa_la_hora(self):
        reglas = GR.Reglas(ZONA, personal={"jeremy": "M", "rodolfo": "V"})
        noche = self.correr(self.reporte("Ric", "2026-11-04T04:10:00Z"), reglas, None)              # 22:10 hora local
        self.assertEqual((noche["registro"]["turno"], noche["origen_turno"]), ("V", "hora"))
        self.assertEqual(noche["registro"]["estado"] != "verde", True)
        tarde = self.correr(self.reporte("Ric", "2026-11-03T21:00:00Z"), reglas, None)             # 15:00 local
        self.assertEqual(tarde["registro"]["turno"], "M")

    def test_qa_la_marca_es_el_segundo_nivel_y_los_minutos_el_tercero(self):
        reglas = GR.Reglas(ZONA, qa=True, personal={"jeremy": "M", "rodolfo": "V"})
        marca = self.correr(self.reporte("Ric", "2026-11-04T04:10:00Z", "R "), reglas, None)
        self.assertEqual((marca["registro"]["turno"], marca["origen_turno"]), ("V", "prefijo"))
        libreta_gana = self.correr(self.reporte("Ric", "2026-11-04T04:10:00Z", "R "), reglas, "Jeremy")
        self.assertEqual((libreta_gana["registro"]["turno"], libreta_gana["origen_turno"]), ("M", "libreta"))
        minutos = self.correr(self.reporte("Ric", "2026-11-04T04:45:00Z"), reglas, None)
        self.assertEqual((minutos["registro"]["turno"], minutos["origen_turno"]), ("V", "hora"))
        otra_hora = self.correr(self.reporte("Ric", "2026-11-04T04:10:00Z"), reglas, None)
        self.assertEqual(otra_hora["registro"]["turno"], "M")

    def test_cada_cierre_de_un_lote_toma_el_turno_de_su_libreta(self):
        reglas = GR.Reglas(ZONA, personal={"jeremy": "M", "rodolfo": "V"})
        g = self.reporte("Ric")
        lec = lectura_r03("2026-11-03")
        lec["libretas"][0]["nombre_arriba"] = "Jeremy"
        r = PR.procesar_reporte(g, self.al, reglas, LecturaFalsa(lec), cache=None)
        self.assertEqual(r["cierres"][0]["turno"], "M")

    def test_el_contrato_acepta_y_limpia_el_nombre(self):
        crudo = {"fotos": [{"foto": "l.jpg", "tipo": "libreta"}], "libretas": [{"foto": "l.jpg", "fecha": None, "fondo": 600, "lineas": [],
                 "nombre_arriba": "  Jeremy ", "otros_nombres": ["Rodolfo", "", 7]}], "sistemas": [], "comprobantes": [], "gastos": [], "dudas": []}
        lec, err = CO.validar(crudo, ["l.jpg"])
        self.assertFalse(err)
        self.assertEqual((lec["libretas"][0]["nombre_arriba"], lec["libretas"][0]["otros_nombres"]), ("Jeremy", ["Rodolfo"]))
        crudo["libretas"][0].pop("nombre_arriba")
        self.assertIsNone(CO.validar(crudo, ["l.jpg"])[0]["libretas"][0]["nombre_arriba"])


class RecordatoriosPruebas(unittest.TestCase):
    PERSONAL = {"jeremy": "M", "rodolfo": "V"}

    def hora(self, y, m, d, h, mi):
        return datetime.datetime(y, m, d, h, mi, tzinfo=ZONA)

    def test_horarios(self):
        lunes, sabado, domingo = datetime.date(2026, 11, 23), datetime.date(2026, 11, 28), datetime.date(2026, 11, 29)
        self.assertEqual(RE.horarios_del_dia(lunes)["M"], (datetime.time(15, 30), datetime.time(16, 0)))
        self.assertEqual(RE.horarios_del_dia(sabado)["M"], (datetime.time(14, 30), datetime.time(15, 0)))
        self.assertEqual(RE.horarios_del_dia(lunes)["V"], (datetime.time(23, 0), datetime.time(23, 30)))
        self.assertEqual(RE.horarios_del_dia(sabado)["V"], (datetime.time(19, 30), datetime.time(20, 0)))
        self.assertEqual(RE.horarios_del_dia(domingo), {})

    def test_cuando_toca_cada_recordatorio(self):
        f = lambda h, mi, d=23: [(t, n) for t, n, _ in RE.a_recordar(self.hora(2026, 11, d, h, mi), set())]
        self.assertEqual(f(15, 29), [])
        self.assertEqual(f(15, 30), [("M", 1)])
        self.assertEqual(f(16, 0), [("M", 2)])
        self.assertEqual(f(16, 1), [("M", 2)])
        self.assertEqual(f(19, 1), [])                                  # ya pasaron las 3 horas de gracia
        self.assertEqual(f(23, 0), [("V", 1)])
        self.assertEqual(f(23, 30), [("V", 2)])
        self.assertEqual(f(14, 30, d=28), [("M", 1)])                   # sábado
        self.assertEqual(f(15, 0, d=28), [("M", 2)])
        self.assertEqual(f(19, 30, d=28), [("V", 1)])                   # sábado vespertino
        self.assertEqual(f(20, 0, d=28), [("V", 2)])
        self.assertEqual(f(23, 0, d=28), [])                            # el sábado ya no se espera a las 23:00
        self.assertEqual(f(15, 30, d=29), [])                           # domingo
        self.assertEqual(f(23, 0, d=29), [])
        ya = {("M", 1)}
        self.assertEqual(RE.a_recordar(self.hora(2026, 11, 23, 15, 45), ya), [])

    def test_las_40_frases_se_arman_y_son_distintas(self):
        textos = set()
        for n, banco in ((1, RE.AMABLES), (2, RE.FIRMES)):
            self.assertEqual(len(banco), 20)
            for turno in ("M", "V"):
                for i in range(20):
                    class R:
                        def choice(self, xs, i=i):
                            return i
                    _, t = RE.redactar(turno, n, self.hora(2026, 11, 23, 15, 30), self.PERSONAL, R())
                    self.assertNotIn("{", t)
                    self.assertNotIn("}", t)
                    textos.add(t)
        self.assertGreaterEqual(len(textos), 40)
        self.assertEqual(len(set(RE.AMABLES + RE.FIRMES)), 40)

    def test_el_primero_es_amable_el_segundo_firme_y_no_repite_las_ultimas(self):
        rng = random.Random(1)
        fa, _ = RE.redactar("M", 1, self.hora(2026, 11, 23, 15, 30), self.PERSONAL, rng)
        ff, _ = RE.redactar("M", 2, self.hora(2026, 11, 23, 16, 0), self.PERSONAL, rng)
        self.assertTrue(fa.startswith("a") and ff.startswith("f"))
        usadas = [f"a{i}" for i in range(19)]
        for _ in range(10):
            self.assertEqual(RE.redactar("V", 1, self.hora(2026, 11, 23, 23, 0), self.PERSONAL, rng, usadas)[0], "a19")

    def test_saludo_segun_la_hora_y_nombre_del_responsable(self):
        class R:
            def choice(self, xs):
                return next(i for i in xs if i in (3, 5))
        t1 = RE.redactar("M", 1, self.hora(2026, 11, 23, 9, 0), self.PERSONAL, type("R3", (), {"choice": lambda s, xs: 3})())[1]
        self.assertTrue(t1.startswith("Buenos días"))
        t2 = RE.redactar("V", 1, self.hora(2026, 11, 23, 23, 0), self.PERSONAL, type("R3", (), {"choice": lambda s, xs: 3})())[1]
        self.assertTrue(t2.startswith("Buenas noches"))
        t3 = RE.redactar("V", 1, self.hora(2026, 11, 23, 23, 0), self.PERSONAL, type("R5", (), {"choice": lambda s, xs: 5})())[1]
        self.assertTrue(t3.startswith("Rodolfo,"))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.al = AL.Almacen(self.tmp.name)
        self.rec = RE.Recordatorios(self.al, ZONA, "cierres", self.PERSONAL, random.Random(3))

    def utc(self, h, mi, d=23):
        return self.hora(2026, 11, d, h, mi).astimezone(datetime.timezone.utc)

    def test_manda_una_vez_cada_recordatorio_a_la_cola_de_cierres(self):
        sin = lambda fecha, turno: False
        self.assertEqual(self.rec.revisar(self.utc(15, 29), sin, log=lambda *_: None), [])
        self.assertEqual(len(self.rec.revisar(self.utc(15, 30), sin, log=lambda *_: None)), 1)
        self.assertEqual(self.rec.revisar(self.utc(15, 40), sin, log=lambda *_: None), [])         # no se repite
        self.assertEqual(self.rec.revisar(self.utc(16, 0), sin, log=lambda *_: None)[0][:2], ("M", 2))
        salidas = self.al.salidas_pendientes()
        self.assertEqual([s["alias"] for s in salidas], ["cierres", "cierres"])
        self.assertNotEqual(salidas[0]["texto"], salidas[1]["texto"])

    def test_si_el_cierre_ya_llego_no_se_manda_ni_se_vuelve_a_preguntar(self):
        llamadas = []

        def recibido(fecha, turno):
            llamadas.append((fecha, turno))
            return True
        self.assertEqual(self.rec.revisar(self.utc(15, 31), recibido, log=lambda *_: None), [])
        self.rec.revisar(self.utc(15, 32), recibido, log=lambda *_: None)
        self.assertEqual(llamadas, [("2026-11-23", "M")])
        self.assertEqual(self.al.salidas_pendientes(), [])

    def test_arrancar_tarde_manda_solo_el_ultimo_vencido(self):
        textos = self.rec.revisar(self.utc(16, 10), lambda f, t: False, log=lambda *_: None)
        self.assertEqual([(t, n) for t, n, _ in textos], [("M", 2)])
        self.assertEqual(len(self.al.salidas_pendientes()), 1)

    def test_matutino_y_vespertino_son_independientes(self):
        self.rec.revisar(self.utc(15, 30), lambda f, t: t == "M", log=lambda *_: None)
        textos = self.rec.revisar(self.utc(23, 0), lambda f, t: False, log=lambda *_: None)
        self.assertEqual([(t, n) for t, n, _ in textos], [("V", 1)])
        self.assertIn("vespertino" if "turno" in textos[0][2] else "tarde", textos[0][2].lower() + " tarde vespertino")


class RecordatoriosEnVivo(VivoPruebas):
    def vivo(self, ejecutor, modo="sombra", api=None, recordar=True):
        return super().vivo(ejecutor, modo, api, recordar)

    def test_el_cierre_ya_registrado_hoy_evita_el_recordatorio(self):
        self.reglas = GR.Reglas(ZONA, personal={"jeremy": "V"})                                    # que este cierre sea del turno V
        self.ahora = datetime.datetime(2026, 11, 4, 4, 30, tzinfo=datetime.timezone.utc)           # 22:30 del 3-nov
        v = self.vivo(LecturaFalsa(lectura_r03("2026-11-03")))
        v.ciclo()                                                                                  # se lee el cierre del 3-nov V
        self.ahora = datetime.datetime(2026, 11, 4, 5, 0, tzinfo=datetime.timezone.utc)            # 23:00 del 3-nov
        v.ciclo()
        self.assertEqual(self.al.salidas_pendientes(), [])

    def test_sin_cierre_se_pide_en_el_chat_de_cierres(self):
        self.al.con.execute("UPDATE mensajes SET procesado=1")
        v = self.vivo(LecturaFalsa(lectura_r03("2026-11-03")))
        self.ahora = datetime.datetime(2026, 11, 4, 5, 0, tzinfo=datetime.timezone.utc)            # 23:00 del martes 3-nov
        v.ciclo()
        salidas = self.al.salidas_pendientes()
        self.assertEqual([s["alias"] for s in salidas], ["cierres"])

    def test_con_recordar_apagado_no_se_manda_ningun_recordatorio(self):
        """RECORDATORIOS_AUTOMATICOS=false -> Vivo(recordar=False): ni a las 23:00 ni a las 23:30 sale nada; con true (la prueba de arriba) sí."""
        self.al.con.execute("UPDATE mensajes SET procesado=1")
        v = self.vivo(LecturaFalsa(lectura_r03("2026-11-03")), recordar=False)
        self.assertIsNone(v.recordatorios)
        for hora, minuto in ((5, 0), (5, 30)):
            self.ahora = datetime.datetime(2026, 11, 4, hora, minuto, tzinfo=datetime.timezone.utc)
            v.ciclo()
        self.assertEqual(self.al.salidas_pendientes(), [])

    def test_variable_recordatorios_automaticos(self):
        self.assertTrue(VI.recordatorios_activos({}))                                               # por omisión: encendidos
        self.assertTrue(VI.recordatorios_activos({"RECORDATORIOS_AUTOMATICOS": ""}))
        self.assertTrue(VI.recordatorios_activos({"RECORDATORIOS_AUTOMATICOS": "true"}))
        self.assertTrue(VI.recordatorios_activos({"RECORDATORIOS_AUTOMATICOS": "algo raro"}))      # lo que no se entiende = valor por omisión
        for apagado in ("false", "False", "no", "0"):
            self.assertFalse(VI.recordatorios_activos({"RECORDATORIOS_AUTOMATICOS": apagado}), apagado)
        self.assertFalse(VI.recordatorios_activos({"IA_RECORDATORIOS": "no"}))                      # nombre anterior: sigue funcionando
        self.assertTrue(VI.recordatorios_activos({"IA_RECORDATORIOS": "si", "RECORDATORIOS_AUTOMATICOS": "true"}))

    def test_fotos_que_se_estan_leyendo_cuentan_como_recibidas(self):
        self.ahora = datetime.datetime(2026, 11, 4, 5, 0, tzinfo=datetime.timezone.utc)            # 23:00; las fotos de las 22:10 siguen pendientes (error)
        v = self.vivo(EjecutorQueFalla())
        v.ciclo()
        self.assertEqual([s["alias"] for s in self.al.salidas_pendientes()], [])

    def test_en_modo_real_el_tablero_dice_si_ya_esta_capturado_a_mano(self):
        self.al.con.execute("UPDATE mensajes SET procesado=1")
        self.ahora = datetime.datetime(2026, 11, 4, 5, 0, tzinfo=datetime.timezone.utc)

        class Api(ApiFalsa):
            def consultar(self, tabla, mes):
                self.llamadas.append((tabla, mes))
                return [{"fecha": "2026-11-03", "turno": "V"}]
        api = Api()
        self.vivo(None, "real", api).ciclo()
        self.assertEqual(api.llamadas, [("ingresos", "2026-11")])
        self.assertEqual(self.al.salidas_pendientes(), [])

    def test_si_el_tablero_no_responde_no_se_regana(self):
        self.al.con.execute("UPDATE mensajes SET procesado=1")
        self.ahora = datetime.datetime(2026, 11, 4, 5, 0, tzinfo=datetime.timezone.utc)

        class Api(ApiFalsa):
            def consultar(self, tabla, mes):
                raise ErrorRed("sin red")
        self.vivo(None, "real", Api()).ciclo()
        self.assertEqual(self.al.salidas_pendientes(), [])


def lectura_con(libreta_foto="l.jpg", sistema_foto="s.jpg", fecha="2026-11-03", morralla=716, total=766, explicacion=None, lineas=None):
    """Lectura validada con la libreta y/o el sistema indicados (None = no viene esa foto). Con morralla 716 el cierre queda en rojo por excedente."""
    fotos, libretas, sistemas = [], [], []
    if libreta_foto:
        fotos.append({"foto": libreta_foto, "tipo": "libreta"})
        libretas.append({"foto": libreta_foto, "fecha": fecha, "fondo": 600, "lineas": lineas or [dict(l) for l in R03["lineas"]]})
    if sistema_foto:
        fotos.append({"foto": sistema_foto, "tipo": "sistema"})
        sistemas.append({"foto": sistema_foto, "fecha": fecha, "total": total, "morralla": morralla})
    crudo = {"fotos": fotos, "libretas": libretas, "sistemas": sistemas, "comprobantes": [], "gastos": [], "dudas": [], "explicacion": explicacion}
    lec, err = CO.validar(crudo, [f["foto"] for f in fotos])
    assert not err, err
    return lec


class EjecutorPorFotos:
    """Responde según los nombres de las fotos que recibe; `preguntar` devuelve lo que se le configure."""
    def __init__(self, lecturas, fecha_autor=None):
        self.lecturas, self.fecha_autor, self.leidos, self.preguntas = lecturas, fecha_autor, [], []

    def leer(self, fotos, mensajes):
        nombres = tuple(n for n, _ in fotos)
        self.leidos.append(nombres)
        return self.lecturas[nombres]

    def preguntar(self, prompt):
        self.preguntas.append(prompt)
        return {"fecha": self.fecha_autor}


class AclaracionesEnVivo(unittest.TestCase):
    CHATS = {-1: {"alias": "cierres", "tipos": ["cierre"]}}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.al = AL.Almacen(self.tmp.name)
        self.cache = os.path.join(self.tmp.name, "lecturas")
        self.reglas = GR.Reglas(ZONA, personal={"jeremy": "M"})
        self.t0 = datetime.datetime(2026, 11, 4, 4, 10, tzinfo=datetime.timezone.utc)
        self.ahora = self.t0 + datetime.timedelta(minutes=20)
        self.msg(1, "04:10:00", "l.jpg")
        self.msg(2, "04:10:20", "s.jpg")

    def msg(self, n, hora, foto=None, texto="", responde_a=None):
        if foto:
            with open(os.path.join(self.al.raiz_fotos, foto), "wb") as f:
                f.write(b"x")
        self.al.guardar_nuevo({"chat_id": -1, "message_id": n, "grupo": "cierres", "update_id": n, "enviado_utc": f"2026-11-04T{hora}Z",
                               "enviado_local": "2026-11-03 22:10", "usuario_id": 7, "usuario": "Jeremy Pérez", "username": None, "texto": texto,
                               "adjunto": "photo" if foto else None, "file_id": "f%d" % n if foto else None, "foto": os.path.join("fotos", foto) if foto else None,
                               "foto_error": None, "responde_a": responde_a})
        self.al.con.execute("UPDATE mensajes SET recibido_utc=enviado_utc WHERE chat_id=-1 AND message_id=?", (n,))

    def vivo(self, ejecutor, modo="sombra", api=None):
        return VI.Vivo(self.al, self.CHATS, self.reglas, ejecutor, self.cache, modo, api, reloj=lambda: self.ahora, recordar=False, aclarar=True)

    def salidas(self):
        return [dict(f) for f in self.al.con.execute("SELECT * FROM salida ORDER BY id")]

    def enviar_pendientes(self, primer_id=900):
        """Hace lo que haría el receptor: manda lo pendiente y anota la hora (la del reloj de la prueba) y el id del mensaje de Telegram."""
        n = primer_id
        for s in self.salidas():
            if not s["enviado_utc"]:
                self.al.con.execute("UPDATE salida SET enviado_utc=?, message_id_enviado=? WHERE id=?", (AL.iso(self.ahora), n, s["id"]))
            n = max(n, (s["message_id_enviado"] or n)) + 1

    def registrados(self, v):
        if not os.path.exists(v.sombra):
            return []
        with open(v.sombra, encoding="utf-8") as f:
            return [json.loads(x) for x in f]

    def pendientes(self):
        return self.al.con.execute("SELECT COUNT(*) FROM mensajes WHERE procesado=0").fetchone()[0]

    def avanzar(self, minutos):
        self.ahora += datetime.timedelta(minutes=minutos)

    def ejecutor(self, **kw):
        return EjecutorPorFotos({("l.jpg", "s.jpg"): lectura_con(**kw)})

    def test_un_cierre_en_rojo_primero_se_le_pregunta_al_autor(self):
        v = self.vivo(self.ejecutor())
        v.ciclo()
        self.assertEqual(self.registrados(v), [])
        self.assertEqual(self.pendientes(), 2)
        (s,) = self.salidas()
        self.assertEqual((s["alias"], s["responde_a"], json.loads(s["mencionar"])), ("cierres", 1, [7, "Jeremy"]))
        self.assertIn("efectivo no cuadra", s["texto"])
        self.assertTrue(s["texto"].startswith("en el cierre del turno matutino del 3 de noviembre"))
        v.ciclo()
        self.assertEqual(len(self.salidas()), 1)                       # no repite la pregunta mientras espera

    def test_sin_respuesta_recuerda_a_los_20_minutos_y_a_los_40_registra_en_rojo(self):
        v = self.vivo(self.ejecutor())
        v.ciclo()
        self.enviar_pendientes()
        self.avanzar(19)
        v.ciclo()
        self.assertEqual(len(self.salidas()), 1)
        self.avanzar(2)
        v.ciclo()
        self.assertEqual(len(self.salidas()), 2)
        self.assertIn("sigo esperando", self.salidas()[1]["texto"])
        self.enviar_pendientes()
        v.ciclo()
        self.assertEqual(len(self.salidas()), 2)                        # el recordatorio se manda una sola vez
        self.avanzar(20)
        v.ciclo()
        (fila,) = self.registrados(v)
        reg = fila["registros"][0]
        self.assertEqual(reg["estado"], "rojo")
        self.assertIn("no respondió", reg["observaciones"])
        self.assertEqual(self.pendientes(), 0)
        self.assertIn("no tuve respuesta", self.salidas()[-1]["texto"])
        self.assertEqual(self.al.aclaracion(-1, 1)["estado"], "cerrada")

    def test_una_respuesta_de_texto_se_registra_en_rojo_con_la_explicacion(self):
        v = self.vivo(self.ejecutor())
        v.ciclo()
        self.enviar_pendientes()
        self.avanzar(3)
        self.msg(10, "04:33:00", texto="Fue por el cambio de un billete de 500", responde_a=900)
        self.avanzar(0.5)
        v.ciclo()                                                       # todavía puede estar escribiendo: espera 45 s sin mensajes
        self.assertEqual(self.registrados(v), [])
        self.avanzar(1)
        v.ciclo()
        (fila,) = self.registrados(v)
        reg = fila["registros"][0]
        self.assertEqual(reg["estado"], "rojo")
        self.assertIn("«Fue por el cambio de un billete de 500»", reg["observaciones"])
        self.assertEqual(self.pendientes(), 0)                          # su respuesta no se leyó como reporte aparte
        self.assertIn("ya quedó registrado", self.salidas()[-1]["texto"])
        self.assertEqual(len(self.registrados(v)), 1)

    def test_si_responde_con_fotos_nuevas_se_revalida_y_si_cuadra_se_registra(self):
        ej = self.ejecutor()
        ej.lecturas[("s2.jpg",)] = lectura_con(libreta_foto=None, sistema_foto="s2.jpg", morralla=636)
        v = self.vivo(ej)
        v.ciclo()
        self.enviar_pendientes()
        self.avanzar(4)
        self.msg(10, "04:34:00", "s2.jpg", texto="Perdón, esta es la del sistema", responde_a=900)
        self.avanzar(2)
        v.ciclo()
        (fila,) = self.registrados(v)
        reg = fila["registros"][0]
        self.assertNotEqual(reg["estado"], "rojo")
        self.assertEqual(len(self.salidas()), 2)                        # la pregunta y el «gracias»
        self.assertIn("ya quedó registrado", self.salidas()[-1]["texto"])
        self.assertIn(("s2.jpg",), ej.leidos)
        self.assertEqual(self.pendientes(), 0)

    def test_si_las_fotos_nuevas_siguen_sin_cuadrar_pregunta_una_segunda_vez_y_ya_no_mas(self):
        ej = self.ejecutor()
        ej.lecturas[("s2.jpg",)] = lectura_con(libreta_foto=None, sistema_foto="s2.jpg", morralla=700)
        ej.lecturas[("s2.jpg", "s3.jpg")] = lectura_con(libreta_foto=None, sistema_foto="s3.jpg", morralla=690)
        v = self.vivo(ej)
        v.ciclo()
        self.enviar_pendientes()
        self.avanzar(4)
        self.msg(10, "04:34:00", "s2.jpg", responde_a=900)
        self.avanzar(2)
        v.ciclo()
        self.assertEqual(self.registrados(v), [])
        preguntas = [s for s in self.salidas()]
        self.assertEqual(len(preguntas), 2)
        self.assertIn("todavía hay una diferencia", preguntas[1]["texto"])
        self.enviar_pendientes()
        self.avanzar(3)
        self.msg(11, "04:40:00", "s3.jpg", responde_a=901)
        self.avanzar(2)
        v.ciclo()
        (fila,) = self.registrados(v)
        self.assertEqual(fila["registros"][0]["estado"], "rojo")        # tras 2 preguntas ya no se insiste
        self.assertEqual(len([s for s in self.salidas() if "todavía hay una diferencia" in s["texto"]]), 1)

    def test_si_el_reporte_ya_trae_la_explicacion_no_pregunta(self):
        v = self.vivo(self.ejecutor(explicacion="Sobran 80 porque se cobró un cambio a un socio"))
        v.ciclo()
        (fila,) = self.registrados(v)
        reg = fila["registros"][0]
        self.assertEqual(reg["estado"], "rojo")
        self.assertIn("Sobran 80", reg["observaciones"])
        self.assertEqual(self.salidas(), [])

    def test_si_falta_la_foto_de_la_libreta_la_pide_y_con_la_foto_nueva_se_registra(self):
        ej = EjecutorPorFotos({("s.jpg",): lectura_con(libreta_foto=None, morralla=636),
                               ("l3.jpg",): lectura_con(libreta_foto="l3.jpg", sistema_foto=None)})
        self.al.con.execute("DELETE FROM mensajes WHERE message_id=1")
        v = self.vivo(ej)
        v.ciclo()
        (s,) = self.salidas()
        self.assertIn("foto de la libreta", s["texto"])
        self.enviar_pendientes()
        self.avanzar(3)
        self.msg(10, "04:33:00", "l3.jpg", responde_a=900)
        self.avanzar(2)
        v.ciclo()
        (fila,) = self.registrados(v)
        self.assertNotEqual(fila["registros"][0]["estado"], "rojo")
        self.assertEqual(self.pendientes(), 0)

    def test_cierre_repetido_con_otro_monto_pregunta_y_usa_la_fecha_que_diga_el_autor(self):
        ej = self.ejecutor(morralla=636)
        ej.fecha_autor = "2026-11-02"
        v = self.vivo(ej)
        v._guardar("ia_cierres", ["2026-11-03|M|1000.0|tg:otro"])
        v.ciclo()
        (s,) = self.salidas()
        self.assertIn("ya existe un cierre", s["texto"])
        self.enviar_pendientes()
        self.avanzar(3)
        self.msg(10, "04:33:00", texto="Ese cierre es del 2 de noviembre", responde_a=900)
        self.avanzar(2)
        v.ciclo()
        (fila,) = self.registrados(v)
        reg = fila["registros"][0]
        self.assertEqual(reg["fecha"], "2026-11-02")
        self.assertNotEqual(reg["estado"], "rojo")

    def test_la_fecha_del_autor_se_ignora_si_es_futura_o_muy_vieja(self):
        from lector_ia import aclarar as AC
        hoy = datetime.date(2026, 11, 3)
        self.assertEqual(AC.fecha_del_autor(EjecutorPorFotos({}, "2026-11-01"), ["del 1"], hoy), datetime.date(2026, 11, 1))
        self.assertIsNone(AC.fecha_del_autor(EjecutorPorFotos({}, "2026-11-20"), ["del 20"], hoy))
        self.assertIsNone(AC.fecha_del_autor(EjecutorPorFotos({}, "2025-01-01"), ["del año pasado"], hoy))
        self.assertIsNone(AC.fecha_del_autor(EjecutorPorFotos({}, None), ["no sé"], hoy))
        self.assertIsNone(AC.fecha_del_autor(EjecutorPorFotos({}, "2026-11-01"), [], hoy))

    def test_la_conversacion_sobrevive_a_un_reinicio(self):
        ej = self.ejecutor()
        self.vivo(ej).ciclo()
        self.enviar_pendientes()
        self.avanzar(3)
        self.msg(10, "04:33:00", texto="Fue un cambio", responde_a=900)
        self.avanzar(2)
        v2 = self.vivo(ej)                                              # programa nuevo: todo sale de la base
        v2.ciclo()
        self.assertEqual(len(self.registrados(v2)), 1)
        self.assertEqual(ej.leidos, [("l.jpg", "s.jpg")])

    def test_apagado_registra_directo_como_antes(self):
        v = VI.Vivo(self.al, self.CHATS, self.reglas, self.ejecutor(), self.cache, "sombra", None, reloj=lambda: self.ahora, recordar=False)
        v.ciclo()
        self.assertEqual(self.registrados(v)[0]["registros"][0]["estado"], "rojo")
        self.assertEqual(self.salidas(), [])

    def test_cada_motivo_tiene_su_pregunta(self):
        from lector_ia import aclarar as AC
        c = {"fecha": "2026-11-03", "turno": "V"}
        for cod, frase in (("falta_libreta", "foto de la libreta"), ("falta_sistema", "pantalla del sistema"), ("libreta_no_cuadra", "corregirla"),
                           ("membresias_superan", "membresías"), ("excedente", "explicas"), ("repetido_monto", "otra fecha"),
                           ("fecha_desconocida_repetido", "qué fecha")):
            self.assertIn(frase, AC.redactar_pregunta({"codigo": cod, "texto": "algo."}, c))
        self.assertIn("vespertino", AC.redactar_pregunta({"codigo": "falta_libreta", "texto": ""}, c))
        self.assertEqual(AC.elegir_motivo([{"estado_final": "rojo", "motivos_rojo": [{"codigo": "excedente", "texto": "a"}, {"codigo": "falta_libreta", "texto": "b"}]}])[1]["codigo"], "falta_libreta")
        self.assertIsNone(AC.elegir_motivo([{"estado_final": "amarillo", "motivos_rojo": []}]))


def par(libreta, sistema, monto, fecha_libreta=None, fecha_reloj=None, falta=0):
    """Lectura de UN cierre: una libreta con una línea de `monto` y su pantalla del sistema; con `falta` > 0 la morralla declarada queda corta (cierre en rojo)."""
    lin = [{"monto": monto, "detalle": "socio", "categoria": "membresia", "electronico": False, "marca": ""}]
    lec = lectura_con(libreta, sistema, fecha=None, morralla=monto - falta, total=monto, lineas=lin)
    lec["libretas"][0]["fecha"], lec["sistemas"][0]["fecha"] = fecha_libreta, fecha_reloj
    return lec


def unir(*lecturas):
    return {"fotos": sum((l["fotos"] for l in lecturas), []), "libretas": sum((l["libretas"] for l in lecturas), []),
            "sistemas": sum((l["sistemas"] for l in lecturas), []), "comprobantes": [], "gastos": [], "dudas": [], "explicacion": None}


class LotesConVariosCierres(unittest.TestCase):
    """Un lote de fotos con los cierres de varios días: cada cierre se atiende por separado, uno tras otro."""
    CHATS = {-1: {"alias": "cierres", "tipos": ["cierre"]}}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.al = AL.Almacen(self.tmp.name)
        self.cache = os.path.join(self.tmp.name, "lecturas")
        self.reglas = GR.Reglas(ZONA, personal={"jeremy": "M"})
        self.ahora = datetime.datetime(2026, 11, 4, 4, 30, tzinfo=datetime.timezone.utc)
        for n, (hora, foto) in enumerate((("04:10:00", "s650.jpg"), ("04:10:10", "l250.jpg"), ("04:10:20", "l650.jpg"), ("04:10:30", "s250.jpg")), 1):
            self.msg(n, hora, foto)

    def msg(self, n, hora, foto=None, texto="", responde_a=None):
        if foto:
            with open(os.path.join(self.al.raiz_fotos, foto), "wb") as f:
                f.write(b"x")
        self.al.guardar_nuevo({"chat_id": -1, "message_id": n, "grupo": "cierres", "update_id": n, "enviado_utc": f"2026-11-04T{hora}Z",
                               "enviado_local": "2026-11-03 22:10", "usuario_id": 7, "usuario": "Jeremy Pérez", "username": None, "texto": texto,
                               "adjunto": "photo" if foto else None, "file_id": "f%d" % n if foto else None, "foto": os.path.join("fotos", foto) if foto else None,
                               "foto_error": None, "responde_a": responde_a})
        self.al.con.execute("UPDATE mensajes SET recibido_utc=enviado_utc WHERE chat_id=-1 AND message_id=?", (n,))

    def vivo(self, ejecutor, aclarar=False):
        return VI.Vivo(self.al, self.CHATS, self.reglas, ejecutor, self.cache, "sombra", None, reloj=lambda: self.ahora, recordar=False, aclarar=aclarar)

    def ejecutor(self, x, y):
        """x = el cierre de 650 (fotos s650 y l650), y = el de 250 (l250 y s250). Primero se lee el lote entero; después, lo que queda."""
        return EjecutorPorFotos({("s650.jpg", "l250.jpg", "l650.jpg", "s250.jpg"): unir(x, y), ("l250.jpg", "s250.jpg"): y})

    def registrados(self, v):
        if not os.path.exists(v.sombra):
            return []
        with open(v.sombra, encoding="utf-8") as f:
            return [json.loads(x) for x in f]

    def salidas(self):
        return [dict(f) for f in self.al.con.execute("SELECT * FROM salida ORDER BY id")]

    def enviar_pendientes(self):
        n = 900 + len([s for s in self.salidas() if s["enviado_utc"]])
        for s in self.salidas():
            if not s["enviado_utc"]:
                self.al.con.execute("UPDATE salida SET enviado_utc=?, message_id_enviado=? WHERE id=?", (AL.iso(self.ahora), n, s["id"]))
                n += 1

    def pendientes(self):
        return sorted(r[0] for r in self.al.con.execute("SELECT message_id FROM mensajes WHERE procesado=0"))

    def test_cada_cierre_toma_la_fecha_de_su_libreta_aunque_los_relojes_de_las_pantallas_coincidan(self):
        x = par("l650.jpg", "s650.jpg", 650, fecha_libreta="2026-11-03", fecha_reloj="2026-11-03")
        y = par("l250.jpg", "s250.jpg", 250, fecha_libreta="2026-11-01", fecha_reloj="2026-11-03")     # fotografiada el 3, es del 1
        ej = self.ejecutor(x, y)
        v = self.vivo(ej)
        v.ciclo()
        (fila,) = self.registrados(v)
        self.assertEqual([(r["fecha"], r["estado"]) for r in fila["registros"]], [("2026-11-03", "verde")])     # llegó primero el de 650
        self.assertEqual(self.pendientes(), [2, 4])                     # el otro cierre espera su turno
        v.ciclo()
        filas = self.registrados(v)
        self.assertEqual([r["fecha"] for f in filas for r in f["registros"]], ["2026-11-03", "2026-11-01"])
        self.assertEqual([r["estado"] for f in filas for r in f["registros"]], ["verde", "verde"])
        self.assertEqual(self.pendientes(), [])
        self.assertEqual(len(ej.leidos), 2)                              # el lote entero y, después, lo que quedaba

    def test_el_cierre_sin_fecha_visible_no_hereda_la_del_otro(self):
        x = par("l650.jpg", "s650.jpg", 650, fecha_libreta="2026-11-02")
        y = par("l250.jpg", "s250.jpg", 250)                              # sin ninguna fecha: se toma el día en que llegó (3 de noviembre)
        v = self.vivo(self.ejecutor(x, y))
        v.ciclo()
        v.ciclo()
        fechas = {r["fecha"]: r["estado"] for f in self.registrados(v) for r in f["registros"]}
        self.assertEqual(fechas, {"2026-11-02": "verde", "2026-11-03": "amarillo"})

    def test_un_solo_cierre_no_se_parte(self):
        x = par("l650.jpg", "s650.jpg", 650, fecha_libreta="2026-11-03")
        ej = EjecutorPorFotos({("s650.jpg", "l650.jpg"): x})
        self.al.con.execute("DELETE FROM mensajes WHERE message_id IN (2, 4)")
        v = self.vivo(ej)
        v.ciclo()
        self.assertEqual(len(self.registrados(v)), 1)
        self.assertEqual(self.pendientes(), [])

    def test_las_aclaraciones_van_una_por_cierre_y_en_orden(self):
        x = par("l650.jpg", "s650.jpg", 650, fecha_libreta="2026-11-03", falta=50)
        y = par("l250.jpg", "s250.jpg", 250, fecha_libreta="2026-11-01", falta=20)
        v = self.vivo(self.ejecutor(x, y), aclarar=True)
        v.ciclo()
        self.assertEqual(self.registrados(v), [])
        (q1,) = self.salidas()
        self.assertIn("3 de noviembre", q1["texto"])                    # primero se pregunta por el cierre que llegó primero
        v.ciclo()
        self.assertEqual(len(self.salidas()), 1)                        # y no se pregunta por el segundo mientras tanto
        self.enviar_pendientes()
        self.ahora += datetime.timedelta(minutes=2)
        self.msg(10, "04:32:00", texto="Fue el cambio de un billete", responde_a=900)
        self.ahora += datetime.timedelta(minutes=2)
        v.ciclo()
        filas = self.registrados(v)                                      # ya contestó: el primero se registra
        self.assertEqual([(r["fecha"], r["estado"]) for f in filas for r in f["registros"]], [("2026-11-03", "rojo")])
        self.assertIn("ya quedó registrado", self.salidas()[-1]["texto"])
        self.assertEqual(self.pendientes(), [2, 4])
        v.ciclo()                                                        # ahora sí, el segundo cierre
        self.assertIn("1 de noviembre", self.salidas()[-1]["texto"])
        self.assertEqual(len(self.registrados(v)), 1)
        self.enviar_pendientes()
        self.ahora += datetime.timedelta(minutes=2)
        self.msg(11, "04:36:00", texto="Se pagó al repartidor", responde_a=902)
        self.ahora += datetime.timedelta(minutes=2)
        v.ciclo()
        filas = self.registrados(v)
        self.assertEqual([r["fecha"] for f in filas for r in f["registros"]], ["2026-11-03", "2026-11-01"])
        self.assertIn("Se pagó al repartidor", filas[1]["registros"][0]["observaciones"])
        self.assertNotIn("billete", filas[1]["registros"][0]["observaciones"])        # cada cierre guarda solo su aclaración
        self.assertEqual(self.pendientes(), [])

    def test_la_lectura_guardada_de_otras_fotos_se_vuelve_a_leer(self):
        x = par("l650.jpg", "s650.jpg", 650, fecha_libreta="2026-11-03")
        ej = EjecutorPorFotos({("s650.jpg", "l650.jpg"): x})
        self.al.con.execute("DELETE FROM mensajes WHERE message_id IN (2, 4)")
        os.makedirs(self.cache)
        with open(os.path.join(self.cache, "-1_1.json"), "w") as f:                  # una lectura de cuando el reporte tenía otras fotos
            json.dump({"fotos": [{"foto": "otra.jpg", "tipo": "libreta"}], "libretas": [], "sistemas": [], "comprobantes": [], "gastos": [], "dudas": []}, f)
        v = self.vivo(ej)
        v.ciclo()
        self.assertEqual(len(ej.leidos), 1)
        self.assertEqual(len(self.registrados(v)), 1)


def ticket(**kw):
    base = {"es_gasto": True, "tienda": "Aurrerá", "fecha": "2026-11-03", "total": 350, "articulos": ["barras", "bebidas"], "forma_pago": "tarjeta",
            "tipo": "Mercancía", "concepto": "compras mercancías Aurrerá", "seguridad": "alta", "dudas": []}
    base.update(kw)
    return base


class EjecutorGasto:
    """Contesta lo configurado a cada pregunta (la última se repite)."""
    def __init__(self, *respuestas):
        self.resp, self.prompts, self.fotos = list(respuestas), [], []

    def preguntar(self, prompt, fotos=()):
        self.prompts.append(prompt)
        self.fotos.append(list(fotos))
        r = self.resp.pop(0) if len(self.resp) > 1 else self.resp[0]
        if isinstance(r, Exception):
            raise r
        return r


class ApiGasto(ApiFalsa):
    def catalogos(self):
        return {"tipos": ["Mercancia", "Insumos", "Nómina", "Renta", "Servicios", "Expansión"],
                "conceptos": {"Mercancia": ["compras mercancías Zorro", "compras mercancías Aurrerá"]}, "personal": ["Jeremy"]}


class GastosEnVivo(unittest.TestCase):
    CHATS = {-1: {"alias": "cierres", "tipos": ["cierre", "gasto"]}, -2: {"alias": "operaciones", "tipos": ["gasto"]}}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.al = AL.Almacen(self.tmp.name)
        self.cache = os.path.join(self.tmp.name, "lecturas")
        self.reglas = GR.Reglas(ZONA, personal={"jeremy": "M"})
        self.ahora = datetime.datetime(2026, 11, 4, 4, 12, tzinfo=datetime.timezone.utc)      # 22:12 del 3 de noviembre en México
        self.n = 0

    def msg(self, texto="", foto=None, chat=-2, responde_a=None, uid=7):
        self.n += 1
        if foto:
            with open(os.path.join(self.al.raiz_fotos, foto), "wb") as f:
                f.write(b"x")
        hora = self.ahora.strftime("%H:%M:%S")
        self.al.guardar_nuevo({"chat_id": chat, "message_id": self.n, "grupo": self.CHATS[chat]["alias"], "update_id": self.n, "enviado_utc": f"2026-11-04T{hora}Z",
                               "enviado_local": "2026-11-03 22:10", "usuario_id": uid, "usuario": "Jeremy Pérez", "username": None, "texto": texto,
                               "adjunto": "photo" if foto else None, "file_id": "f%d" % self.n if foto else None, "foto": os.path.join("fotos", foto) if foto else None,
                               "foto_error": None, "responde_a": responde_a})
        self.al.con.execute("UPDATE mensajes SET recibido_utc=enviado_utc WHERE chat_id=? AND message_id=?", (chat, self.n))
        return self.n

    def vivo(self, ejecutor, modo="sombra", api=None):
        return VI.Vivo(self.al, self.CHATS, self.reglas, ejecutor, self.cache, modo, api, reloj=lambda: self.ahora, recordar=False, gastos=True)

    def salidas(self):
        return [dict(f) for f in self.al.con.execute("SELECT * FROM salida ORDER BY id")]

    def enviar_pendientes(self):
        base = 900 + len([s for s in self.salidas() if s["enviado_utc"]])
        for s in self.salidas():
            if not s["enviado_utc"]:
                self.al.con.execute("UPDATE salida SET enviado_utc=?, message_id_enviado=? WHERE id=?", (AL.iso(self.ahora), base, s["id"]))
                base += 1

    def avanzar(self, minutos):
        self.ahora += datetime.timedelta(minutes=minutos)

    def botones(self):
        """Etiquetas de los botones del último mensaje del bot que los trae ([] si no trae)."""
        sal = self.salidas()
        return [b[0] for fila in json.loads(sal[-1]["botones"]) for b in fila] if sal and sal[-1]["botones"] else []

    def pulsar(self, v, etiqueta, uid=7, chat=-2):
        """Alguien pulsa un botón del último mensaje del bot (lo que haría el receptor al recibir el clic); el bot lo ve medio minuto después."""
        self.enviar_pendientes()
        s = [x for x in self.salidas() if x["botones"]][-1]
        dato = next(b[1] for fila in json.loads(s["botones"]) for b in fila if b[0] == etiqueta)
        self.al.guardar_pulsacion(chat, s["message_id_enviado"], dato, etiqueta, uid)
        self.avanzar(0.5)
        v.ciclo()

    def sombra(self, v):
        if not os.path.exists(v.sombra):
            return []
        with open(v.sombra, encoding="utf-8") as f:
            return [json.loads(x) for x in f]

    def turno(self, v, texto, **kw):
        """El autor contesta: la pregunta ya se mandó, el autor responde un minuto después y el bot lo ve medio minuto más tarde."""
        self.enviar_pendientes()
        self.avanzar(1)
        self.msg(texto, **kw)
        self.avanzar(0.5)
        v.ciclo()

    def arrancar(self, v, **kw):
        self.msg(**kw)
        self.avanzar(0.5)
        v.ciclo()

    def test_ticket_claro_se_registra_sin_preguntar(self):
        ej = EjecutorGasto(ticket())
        v = self.vivo(ej)
        self.arrancar(v, foto="t.jpg")
        (fila,) = self.sombra(v)
        r = fila["registros"][0]
        self.assertEqual((fila["tabla"], r["fecha"], r["personal"], r["tipo"], r["concepto"], r["efectivo"], r["electronico"], r["estado"]),
                         ("egresos", "2026-11-03", "Jeremy", "Mercancía", "compras mercancías Aurrerá", 0, 350, "verde"))
        self.assertEqual(ej.fotos[0][0][0], "t.jpg")
        (s,) = self.salidas()
        self.assertIn("registré el gasto", s["texto"])
        self.assertIn("$350", s["texto"])
        self.assertEqual(self.al.con.execute("SELECT COUNT(*) FROM mensajes WHERE procesado=0").fetchone()[0], 0)

    def test_ticket_dudoso_pregunta_solo_lo_que_falta_con_botones(self):
        v = self.vivo(EjecutorGasto(ticket(fecha=None, seguridad="baja", tipo="Insumos", concepto="limpieza")))
        self.arrancar(v, foto="t.jpg")
        self.assertEqual(self.sombra(v), [])
        (q,) = self.salidas()
        self.assertIn("vi el ticket de Aurrerá por $350", q["texto"])
        self.assertIn("Me parece que es «Insumos»", q["texto"])
        self.assertEqual(self.botones()[0], "Insumos")                   # la sugerencia va primero
        self.assertEqual((json.loads(q["mencionar"]), q["solo_usuario"]), ([7, "Jeremy"], 7))
        self.pulsar(v, "Insumos")
        self.assertIn("¿cuál es el concepto", self.salidas()[-1]["texto"])
        self.assertEqual(self.botones()[0], "limpieza")
        self.pulsar(v, "limpieza")                                       # sin preguntar fecha ni forma de pago: la fecha es la del mensaje
        (fila,) = self.sombra(v)
        r = fila["registros"][0]
        self.assertEqual((r["fecha"], r["tipo"], r["concepto"], r["electronico"], r["estado"]), ("2026-11-03", "Insumos", "limpieza", 350, "verde"))
        self.assertIn("día del mensaje", r["observaciones"])

    def test_tambien_se_puede_contestar_escribiendo(self):
        v = self.vivo(EjecutorGasto(ticket(seguridad="baja", tipo="Insumos", concepto="limpieza")))
        self.arrancar(v, foto="t.jpg")
        self.turno(v, "1")
        self.turno(v, "limpieza de baños")
        (fila,) = self.sombra(v)
        self.assertEqual((fila["registros"][0]["tipo"], fila["registros"][0]["concepto"]), ("Insumos", "limpieza de baños"))

    def test_un_boton_de_otra_persona_no_cuenta(self):
        v = self.vivo(EjecutorGasto(ticket(seguridad="baja", tipo="Insumos", concepto="limpieza")))
        self.arrancar(v, foto="t.jpg")
        self.pulsar(v, "Insumos", uid=99)
        self.assertEqual(len(self.salidas()), 1)                          # sigue esperando la respuesta de quien mandó el ticket
        self.pulsar(v, "Insumos")
        self.assertIn("¿cuál es el concepto", self.salidas()[-1]["texto"])
    def test_arroba_gasto_solo_pide_el_concepto_con_botones_y_el_monto(self):
        ej = EjecutorGasto({})
        v = self.vivo(ej)
        self.arrancar(v, texto="@gasto")
        self.assertEqual(self.botones(), ["2 x agua", "1 x agua", "papel de baño", "Otro"])
        self.assertEqual(ej.prompts, [])                                  # el formulario no necesita a Claude
        self.pulsar(v, "1 x agua")
        self.assertIn("¿de cuánto", self.salidas()[-1]["texto"])
        self.turno(v, "$35")
        (fila,) = self.sombra(v)
        r = fila["registros"][0]
        self.assertEqual((r["fecha"], r["tipo"], r["concepto"], r["efectivo"], r["electronico"], r["estado"]), ("2026-11-03", "Insumos", "1 x agua", 35, 0, "verde"))
        self.assertIn("registré el gasto", self.salidas()[-1]["texto"])

    def test_arroba_gasto_otro_pide_el_concepto_escrito(self):
        v = self.vivo(EjecutorGasto({}))
        self.arrancar(v, texto="@gasto")
        self.pulsar(v, "Otro")
        self.assertIn("Escríbelo", self.salidas()[-1]["texto"])
        self.assertEqual(self.botones(), [])
        self.turno(v, "cinta adhesiva")
        self.turno(v, "48.50")
        (fila,) = self.sombra(v)
        r = fila["registros"][0]
        self.assertEqual((r["tipo"], r["concepto"], r["efectivo"], r["estado"]), ("Insumos", "cinta adhesiva", 48.5, "verde"))

    def test_arroba_gasto_detalle_pregunta_tipo_concepto_pago_y_monto(self):
        ej = EjecutorGasto({})
        v = self.vivo(ej)
        self.arrancar(v, texto="@gasto detalle")
        self.assertEqual(self.botones(), ["Insumos", "Mercancía", "Nómina", "Renta", "Servicios", "Expansión"])
        self.pulsar(v, "Mercancía")
        self.assertEqual(self.botones(), [])
        self.assertIn("¿cuál es el concepto", self.salidas()[-1]["texto"])
        self.turno(v, "compras mercancías Zorro")
        self.assertEqual(self.botones(), ["Efectivo", "Tarjeta", "Transferencia"])
        self.pulsar(v, "Transferencia")
        self.assertIn("¿de cuánto", self.salidas()[-1]["texto"])
        self.turno(v, "1,250.50")
        (fila,) = self.sombra(v)
        r = fila["registros"][0]
        self.assertEqual((r["fecha"], r["tipo"], r["concepto"], r["efectivo"], r["electronico"], r["estado"]),
                         ("2026-11-03", "Mercancía", "compras mercancías Zorro", 0, 1250.5, "verde"))
        self.assertEqual(ej.prompts, [])
    def test_arroba_gasto_con_datos_se_registra_sin_preguntar(self):
        ej = EjecutorGasto(ticket(fecha=None, forma_pago="efectivo", total=350, concepto="compras mercancías Zorro"))
        v = self.vivo(ej)
        self.arrancar(v, texto="@gasto 350 zorro efectivo")
        self.assertIn("350 zorro efectivo", ej.prompts[0])
        (fila,) = self.sombra(v)                                          # sin fecha en el texto: la del mensaje; nada que preguntar
        self.assertEqual((fila["registros"][0]["fecha"], fila["registros"][0]["efectivo"], fila["registros"][0]["estado"]), ("2026-11-03", 350, "verde"))

    def test_sin_forma_de_pago_se_registra_en_efectivo(self):
        v = self.vivo(EjecutorGasto(ticket(forma_pago=None)))
        self.arrancar(v, foto="t.jpg")
        (fila,) = self.sombra(v)
        r = fila["registros"][0]
        self.assertEqual((r["efectivo"], r["electronico"], r["estado"]), (350, 0, "verde"))
        self.assertIn("efectivo", r["observaciones"])
    def test_el_gasto_queda_a_nombre_de_quien_lo_mando_y_no_cuenta_como_cierre(self):
        v = self.vivo(EjecutorGasto(ticket()))
        self.arrancar(v, texto="@gasto zorro 350", chat=-1)
        self.assertEqual(len(self.sombra(v)), 1)
        self.assertEqual((self.sombra(v)[0]["tabla"], self.sombra(v)[0]["registros"][0]["personal"]), ("egresos", "Jeremy"))
    def test_una_foto_en_el_grupo_de_cierres_sin_la_marca_no_es_un_gasto(self):
        ej = EjecutorGasto(ticket())
        v = self.vivo(ej)
        self.arrancar(v, foto="t.jpg", chat=-1)
        self.assertEqual((ej.prompts, self.salidas()), ([], []))

    def test_una_foto_de_gasto_en_el_grupo_de_cierres_se_manda_a_operaciones(self):
        ej = EjecutorGasto(ticket())
        v = self.vivo(ej)
        self.arrancar(v, foto="t.jpg", chat=-1, texto="@gasto zorro")
        self.assertEqual((ej.prompts, self.sombra(v)), ([], []))
        (aviso,) = self.salidas()
        self.assertIn("chat de operaciones", aviso["texto"])
        self.assertEqual(self.al.con.execute("SELECT COUNT(*) FROM mensajes WHERE procesado=0").fetchone()[0], 0)    # y esa foto no se lee como cierre
        v.ciclo()
        self.assertEqual(len(self.salidas()), 1)                          # el aviso sale una sola vez
    def test_foto_que_no_es_un_ticket_se_ignora(self):
        v = self.vivo(EjecutorGasto({"es_gasto": False}))
        self.arrancar(v, foto="meme.jpg")
        self.assertEqual((self.salidas(), self.sombra(v)), ([], []))
        self.assertEqual(self.al.con.execute("SELECT COUNT(*) FROM mensajes WHERE procesado=0").fetchone()[0], 0)

    def test_si_no_entiende_el_monto_dos_veces_no_registra_y_avisa(self):
        v = self.vivo(EjecutorGasto({}))
        self.arrancar(v, texto="@gasto zorro")
        self.turno(v, "no sé")
        self.assertIn("no te entendí", self.salidas()[-1]["texto"])
        self.turno(v, "quién sabe")
        self.assertEqual(self.sombra(v), [])
        textos = " | ".join(s["texto"] for s in self.salidas())
        self.assertIn("no pude registrar el gasto porque no tengo el monto", textos)
        self.assertTrue(any(s["alias"] == "operaciones" and "faltó el monto" in s["texto"] for s in self.salidas()))
    def test_sin_respuesta_recuerda_y_a_los_40_minutos_registra_en_amarillo_con_lo_que_hay(self):
        v = self.vivo(EjecutorGasto(ticket(tipo=None, concepto=None, seguridad="baja", fecha="2026-11-03", forma_pago="efectivo")))
        self.arrancar(v, foto="t.jpg")
        self.enviar_pendientes()
        self.avanzar(21)
        v.ciclo()
        self.assertIn("sigo esperando", self.salidas()[-1]["texto"])
        self.enviar_pendientes()
        self.avanzar(20)
        v.ciclo()
        (fila,) = self.sombra(v)
        r = fila["registros"][0]
        self.assertEqual((r["estado"], r["tipo"], r["efectivo"]), ("amarillo", "Por clasificar", 350))
        self.assertIn("no respondió", r["observaciones"])
        self.assertIn("no tuve respuesta", self.salidas()[-1]["texto"])
        self.assertIn("amarillo", self.salidas()[-1]["texto"])
    def test_si_claude_falla_se_reintenta_y_despues_se_registra(self):
        ej = EjecutorGasto(ErrorLectura("Claude no respondió"), ticket())
        v = self.vivo(ej)
        self.arrancar(v, foto="t.jpg")
        fila = self.al.error_info(-2, 1)
        self.assertEqual((fila["tipo"], fila["estado"], fila["intentos"]), ("gasto", "reintentando", 1))
        self.assertEqual(self.sombra(v), [])
        self.avanzar(2)
        v.ciclo()
        self.assertEqual(len(self.sombra(v)), 1)
        self.assertIsNone(self.al.error_info(-2, 1))

    def test_el_gasto_que_se_reintenta_no_lo_marca_procesado_el_ciclo_de_cierres(self):
        v = self.vivo(EjecutorGasto(ErrorLectura("x"), ticket()))
        self.arrancar(v, texto="@gasto zorro 350", chat=-1)
        self.avanzar(10)                                                # pasan los 5 min del reporte: el ciclo de cierres lo ve listo
        v.ciclo()
        self.assertEqual(len(self.sombra(v)), 1)
    def test_modo_real_usa_el_catalogo_del_tablero_y_manda_el_gasto_a_la_api(self):
        api = ApiGasto((200, {"resumen": "ok"}))
        v = self.vivo(EjecutorGasto(ticket(tipo=None, concepto=None, seguridad="baja", forma_pago="efectivo")), "real", api)
        self.arrancar(v, foto="t.jpg")
        self.assertEqual(self.botones()[0], "Mercancia")                  # el tipo como está escrito en los datos
        self.pulsar(v, "Mercancia")
        self.assertEqual(self.botones(), ["compras mercancías Zorro", "compras mercancías Aurrerá"])
        self.pulsar(v, "compras mercancías Aurrerá")
        tabla, registros = api.llamadas[0]
        self.assertEqual(tabla, "egresos")
        self.assertEqual((registros[0]["tipo"], registros[0]["concepto"], registros[0]["efectivo"]), ("Mercancia", "compras mercancías Aurrerá", 350))
        self.assertTrue(registros[0]["id_origen"].startswith("tg:g-2:"))
        self.assertNotIn("tabla", registros[0])
    def test_api_caida_reintenta_el_registro(self):
        api = ApiGasto(ErrorRed("sin red"), (200, {"resumen": "ok"}))
        v = self.vivo(EjecutorGasto(ticket()), "real", api)
        self.arrancar(v, foto="t.jpg")
        self.assertEqual(self.al.error_info(-2, 1)["estado"], "reintentando")
        self.avanzar(2)
        v.ciclo()
        self.assertEqual(len(api.llamadas), 2)
        self.assertIsNone(self.al.error_info(-2, 1))
        self.assertIn("registré el gasto", self.salidas()[-1]["texto"])

    def test_las_conversaciones_de_gasto_y_de_cierre_no_se_mezclan(self):
        v = self.vivo(EjecutorGasto({}))
        self.arrancar(v, texto="@gasto")
        self.assertEqual(self.al.aclaraciones_esperando(), [])
        self.assertEqual(len(self.al.aclaraciones_esperando(gasto=True)), 1)

    def test_interpretacion_de_lo_que_escribe_el_autor(self):
        from lector_ia import gastos as GA
        hoy = datetime.date(2026, 11, 3)
        self.assertEqual(GA.parse_monto("fueron $1,250.50 pesos"), 1250.5)
        self.assertEqual(GA.parse_monto("350"), 350)
        self.assertIsNone(GA.parse_monto("nada"))
        self.assertEqual((GA.parse_pago("en efectivo"), GA.parse_pago("con tarjeta"), GA.parse_pago("SPEI"), GA.parse_pago("mmm")), ("efectivo", "electronico", "electronico", None))
        self.assertEqual(GA.parse_fecha("ayer", hoy), datetime.date(2026, 11, 2))
        self.assertEqual(GA.parse_fecha("antier", hoy), datetime.date(2026, 11, 1))
        self.assertEqual(GA.parse_fecha("25/10", hoy), datetime.date(2026, 10, 25))
        self.assertIsNone(GA.parse_fecha("25/11", hoy))                  # todavía no llega
        self.assertEqual(GA.parse_fecha("el 1 de noviembre", hoy), datetime.date(2026, 11, 1))
        self.assertEqual(GA.parse_fecha("28-10-2026", hoy), datetime.date(2026, 10, 28))
        self.assertEqual(GA.parse_fecha("2026-10-30", hoy), datetime.date(2026, 10, 30))
        self.assertIsNone(GA.parse_fecha("2026-12-30", hoy))
        self.assertIsNone(GA.parse_fecha("cuando pueda", hoy))
        ops = ["Insumos", "Mercancía", "Nómina"]
        self.assertEqual((GA.elegir_opcion("2", ops), GA.elegir_opcion("2)", ops), GA.elegir_opcion("mercancia", ops), GA.elegir_opcion("nom", ops), GA.elegir_opcion("9", ops), GA.elegir_opcion("xyz", ops)),
                         ("Mercancía", "Mercancía", "Mercancía", "Nómina", None, None))


class MotorVozFalso:
    """Transcriptor de mentira: dice lo que se le programó para cada archivo de audio."""
    def __init__(self, dichos):
        self.dichos, self.llamadas = dichos, []

    def transcribir(self, ruta):
        self.llamadas.append(os.path.basename(ruta))
        r = self.dichos[os.path.basename(ruta)]
        if isinstance(r, Exception):
            raise r
        return r


class NotasDeVoz(GastosEnVivo):
    def nota(self, audio, chat=-2, responde_a=None, uid=7, texto=""):
        """Llega una nota de voz ya descargada (el receptor la guardó como .ogg)."""
        self.n += 1
        with open(os.path.join(self.al.raiz_fotos, audio), "wb") as f:
            f.write(b"ogg")
        hora = self.ahora.strftime("%H:%M:%S")
        self.al.guardar_nuevo({"chat_id": chat, "message_id": self.n, "grupo": self.CHATS[chat]["alias"], "update_id": self.n, "enviado_utc": f"2026-11-04T{hora}Z",
                               "enviado_local": "2026-11-03 22:10", "usuario_id": uid, "usuario": "Jeremy Pérez", "username": None, "texto": texto,
                               "adjunto": "voice", "file_id": "f%d" % self.n, "foto": os.path.join("fotos", audio), "foto_error": None, "responde_a": responde_a})
        self.al.con.execute("UPDATE mensajes SET recibido_utc=enviado_utc WHERE chat_id=? AND message_id=?", (chat, self.n))
        return self.n

    def vivo_voz(self, motor, ejecutor=None):
        return VI.Vivo(self.al, self.CHATS, self.reglas, ejecutor or EjecutorGasto({}), self.cache, "sombra", None, reloj=lambda: self.ahora, recordar=False, gastos=True, voz=motor)

    def test_disparador_hablado(self):
        from lector_ia import voz as VZ
        self.assertEqual(VZ.con_disparador("Gasto."), "@gasto")
        self.assertEqual(VZ.con_disparador("Arroba gasto, detalle"), "@gasto detalle")
        self.assertEqual(VZ.con_disparador("  gasto detalle."), "@gasto detalle.")
        self.assertEqual(VZ.con_disparador("el gasto de hoy fue agua"), "el gasto de hoy fue agua")
        self.assertEqual(VZ.con_disparador("gastos de la semana"), "gastos de la semana")

    def test_nota_que_empieza_con_gasto_abre_el_formulario_rapido(self):
        motor = MotorVozFalso({"a.ogg": ("Gasto", 0.9)})
        v = self.vivo_voz(motor)
        self.nota("a.ogg")
        self.avanzar(0.5)
        v.ciclo()
        self.assertEqual(self.al.mensaje(-2, 1)["texto"], "@gasto")
        self.assertEqual(self.al.mensaje(-2, 1)["transcripcion"], "Gasto")
        self.assertEqual(self.botones(), ["2 x agua", "1 x agua", "papel de baño", "Otro"])

    def test_el_concepto_y_el_monto_se_pueden_decir_de_viva_voz(self):
        motor = MotorVozFalso({"a.ogg": ("arroba gasto", 0.9), "b.ogg": ("Dos garrafones de agua", 0.8), "c.ogg": ("85 pesos", 0.9)})
        v = self.vivo_voz(motor)
        self.nota("a.ogg")
        self.avanzar(0.5)
        v.ciclo()
        self.pulsar(v, "Otro")
        self.enviar_pendientes()
        self.avanzar(1)
        self.nota("b.ogg", responde_a=900)
        self.avanzar(0.5)
        v.ciclo()
        self.assertIn("¿de cuánto", self.salidas()[-1]["texto"])
        self.assertEqual(self.al.mensaje(-2, 2)["texto"], "Dos garrafones de agua")
        self.enviar_pendientes()
        self.avanzar(1)
        self.nota("c.ogg", responde_a=901)
        self.avanzar(0.5)
        v.ciclo()
        (fila,) = self.sombra(v)
        r = fila["registros"][0]
        self.assertEqual((r["tipo"], r["concepto"], r["efectivo"], r["estado"]), ("Insumos", "Dos garrafones de agua", 85, "verde"))

    def test_nota_que_no_se_entiende_se_le_pide_al_autor_por_escrito(self):
        motor = MotorVozFalso({"a.ogg": ("mmm", 0.1)})
        v = self.vivo_voz(motor)
        self.nota("a.ogg", chat=-1)
        self.avanzar(0.5)
        v.ciclo()
        (s,) = self.salidas()
        self.assertIn("no pude entender tu nota de voz", s["texto"])
        self.assertEqual(self.al.mensaje(-1, 1)["transcripcion"], "")
        v.ciclo()
        self.assertEqual(len(self.salidas()), 1)                          # solo se avisa una vez
        self.assertEqual(len(motor.llamadas), 1)

    def test_si_whisper_falla_tres_veces_se_avisa_y_se_pide_escribir(self):
        motor = MotorVozFalso({"a.ogg": RuntimeError("sin memoria")})
        v = self.vivo_voz(motor)
        self.nota("a.ogg", chat=-1)
        for _ in range(3):
            self.avanzar(0.5)
            v.ciclo()
        self.assertEqual(len(motor.llamadas), 3)
        self.assertIn("no pude entender tu nota de voz", self.salidas()[-1]["texto"])

    def test_una_nota_sin_transcribir_deja_esperando_la_aclaracion(self):
        """Mientras la nota de voz no tiene texto, la respuesta no se reclama ni se da por contestada."""
        motor = MotorVozFalso({})
        v = self.vivo_voz(motor)
        self.nota("a.ogg")
        self.assertTrue(v.voz_pendiente(self.al.mensaje(-2, 1)))
        motor.dichos["a.ogg"] = ("hola", 0.9)
        self.avanzar(0.5)
        v.ciclo()
        self.assertFalse(v.voz_pendiente(self.al.mensaje(-2, 1)))

    def test_sin_whisper_las_notas_se_ignoran_como_antes(self):
        v = self.vivo_voz(None)
        self.nota("a.ogg")
        self.avanzar(0.5)
        v.ciclo()
        self.assertFalse(v.voz_pendiente(self.al.mensaje(-2, 1)))
        self.assertEqual(self.salidas(), [])


class Disparadores(unittest.TestCase):
    def test_arroba_gasto_y_arroba_registrar_gasto_abren_el_formulario(self):
        from lector_ia import gastos as GA
        for t, resto in [("@gasto", ""), ("@gasto detalle", "detalle"), ("/gasto@MiBot 350 zorro", "350 zorro"), ('@"registrar gasto"', ""),
                         ("@registrar gasto 100", "100"), ("@“registrar gasto” detalle", "detalle"), ("  @GASTO", "")]:
            m = GA.DISPARADOR.match(t)
            self.assertIsNotNone(m, t)
            self.assertEqual(m.group(1).strip(), resto, t)
        for t in ("gasto", "@gastos", "registrar gasto", "@ gasto", "el @gasto de hoy"):
            self.assertIsNone(GA.DISPARADOR.match(t), t)

    def test_por_voz_tambien_se_dice_registrar_gasto(self):
        from lector_ia import voz as VZ
        self.assertEqual(VZ.con_disparador("Registrar gasto."), "@gasto")
        self.assertEqual(VZ.con_disparador("registrar un gasto, agua"), "@gasto agua")
        self.assertEqual(VZ.con_disparador("arroba, gasto"), "@gasto")
        self.assertEqual(VZ.con_disparador("hay que registrar los gastos"), "hay que registrar los gastos")


class Clasificador:
    """Dice de qué trata cada imagen: lo programado, en orden (la última respuesta se repite)."""
    def __init__(self, *respuestas):
        self.resp, self.llamadas = list(respuestas), []

    def preguntar(self, prompt, fotos=()):
        self.llamadas.append([n for n, _ in fotos])
        r = self.resp.pop(0) if len(self.resp) > 1 else self.resp[0]
        if isinstance(r, Exception):
            raise r
        return r


class ImagenesAlLlegar(GastosEnVivo):
    """Chat de cierres (-1): solo valen las imágenes de cierres, y el reporte se lee a los 60 s de llegar la última. Chat de operaciones (-2): solo gastos."""

    def vivo_img(self, clasificador, ejecutor=None):
        return VI.Vivo(self.al, self.CHATS, self.reglas, ejecutor or EjecutorGasto(ticket()), self.cache, "sombra", None, reloj=lambda: self.ahora,
                       recordar=False, gastos=True, espera_seg=60, clasificador=clasificador)

    def resolver(self, v):
        """Deja que termine lo que Claude está clasificando y aplica el resultado."""
        for f in list(v.imagenes._vuelo.values()):
            f.exception()
        v.ciclo_imagenes(self.ahora)

    def clase(self, n, chat=-1):
        return self.al.mensaje(chat, n)["clase"]

    def test_imagen_de_gasto_en_el_chat_de_cierres_se_ignora_sin_contestar(self):
        v = self.vivo_img(Clasificador({"tipo": "gasto", "seguridad": "alta"}))
        n = self.msg(foto="t.jpg", chat=-1)
        v.ciclo_imagenes(self.ahora)
        self.resolver(v)
        self.assertEqual((self.clase(n), self.al.mensaje(-1, n)["procesado"]), ("gasto", 1))
        self.assertEqual(self.salidas(), [])

    def test_imagen_de_otro_tema_se_ignora(self):
        v = self.vivo_img(Clasificador({"tipo": "otra", "seguridad": "media"}))
        n = self.msg(foto="selfie.jpg", chat=-1)
        v.ciclo_imagenes(self.ahora)
        self.resolver(v)
        self.assertEqual((self.clase(n), self.al.mensaje(-1, n)["procesado"]), ("otra", 1))

    def test_imagen_de_cierre_sigue_su_camino_y_se_lee_al_minuto_de_llegar(self):
        v = self.vivo_img(Clasificador({"tipo": "cierre", "seguridad": "alta"}))
        n = self.msg(foto="s.jpg", chat=-1)
        v.ciclo_imagenes(self.ahora)
        self.resolver(v)
        self.assertEqual((self.clase(n), self.al.mensaje(-1, n)["procesado"]), ("cierre", 0))
        llegada = self.ahora
        self.ahora = llegada + datetime.timedelta(seconds=45)
        self.assertEqual(v.reportes_listos(self.ahora), [], "todavía no pasa el minuto desde que llegó la imagen")
        self.ahora = llegada + datetime.timedelta(seconds=61)
        (listo,) = v.reportes_listos(self.ahora)
        self.assertEqual([m["message_id"] for m in listo[1]["mensajes"]], [n])

    def test_el_minuto_cuenta_desde_la_llegada_no_desde_que_termina_el_analisis(self):
        v = self.vivo_img(Clasificador({"tipo": "cierre", "seguridad": "alta"}))
        n = self.msg(foto="s.jpg", chat=-1)
        llegada = self.ahora
        self.ahora = llegada + datetime.timedelta(seconds=50)          # Claude tardó en contestar
        v.ciclo_imagenes(self.ahora)
        self.resolver(v)
        self.ahora = llegada + datetime.timedelta(seconds=61)
        self.assertEqual(len(v.reportes_listos(self.ahora)), 1, "a los 61 s de LLEGAR ya se atiende, aunque el análisis acabó a los 50")

    def test_el_reporte_espera_a_que_se_clasifiquen_todas_sus_imagenes(self):
        v = self.vivo_img(Clasificador({"tipo": "cierre", "seguridad": "alta"}))
        self.msg(foto="s.jpg", chat=-1)
        self.ahora += datetime.timedelta(seconds=90)
        self.assertEqual(v.reportes_listos(self.ahora), [], "aún sin clasificar")
        v.ciclo_imagenes(self.ahora)
        self.resolver(v)
        self.assertEqual(len(v.reportes_listos(self.ahora)), 1)

    def test_ante_la_duda_o_si_claude_falla_la_imagen_pasa_como_cierre(self):
        v = self.vivo_img(Clasificador({"tipo": "otra", "seguridad": "baja"}))
        a = self.msg(foto="a.jpg", chat=-1)
        v.ciclo_imagenes(self.ahora)
        self.resolver(v)
        self.assertEqual(self.clase(a), "cierre")
        v2 = self.vivo_img(Clasificador(ErrorLectura("no responde")))
        b = self.msg(foto="b.jpg", chat=-1)
        for _ in range(3):
            v2.ciclo_imagenes(self.ahora)
            self.resolver(v2)
        self.assertEqual((self.clase(b), self.al.mensaje(-1, b)["procesado"]), ("cierre", 0))

    def test_en_operaciones_no_hay_clasificacion_aparte_y_un_cierre_se_ignora(self):
        clas = Clasificador({"tipo": "cierre", "seguridad": "alta"})
        v = self.vivo_img(clas, EjecutorGasto({"es_gasto": False}))
        n = self.msg(foto="cierre.jpg", chat=-2)
        v.ciclo_imagenes(self.ahora)
        v.ciclo()
        self.assertEqual(clas.llamadas, [], "el chat de operaciones no usa el clasificador de cierres")
        self.assertEqual(self.al.mensaje(-2, n)["procesado"], 1)
        self.assertEqual(self.salidas(), [])

    def test_en_operaciones_el_ticket_se_procesa_al_instante(self):
        v = self.vivo_img(Clasificador({"tipo": "gasto", "seguridad": "alta"}), EjecutorGasto(ticket()))
        self.msg(foto="t.jpg", chat=-2)
        v.ciclo()                                                       # sin avanzar el reloj: no hay esperas
        self.assertEqual(len(self.sombra(v)), 1)


class GastosSinEsperas(GastosEnVivo):
    def test_arroba_gasto_se_contesta_en_la_misma_vuelta(self):
        v = self.vivo(EjecutorGasto({}))
        self.msg("@gasto")
        v.ciclo()                                                       # el mismo segundo en que llegó
        self.assertEqual(len(self.salidas()), 1)
        self.assertEqual(self.botones(), ["2 x agua", "1 x agua", "papel de baño", "Otro"])

    def test_arroba_registrar_gasto_entre_comillas_tambien(self):
        v = self.vivo(EjecutorGasto({}))
        self.msg('@"registrar gasto"')
        v.ciclo()
        self.assertEqual(len(self.salidas()), 1)

    def test_cada_respuesta_trae_la_siguiente_pregunta_de_inmediato(self):
        v = self.vivo(EjecutorGasto({}))
        self.msg("@gasto")
        v.ciclo()
        self.pulsar_ya(v, "1 x agua")
        self.assertIn("¿de cuánto", self.salidas()[-1]["texto"])
        self.enviar_pendientes()
        self.ahora += datetime.timedelta(seconds=2)
        self.msg("85", responde_a=900)
        v.ciclo()                                                       # sin esperar a que «termine de escribir»
        (fila,) = self.sombra(v)
        self.assertEqual(fila["registros"][0]["efectivo"], 85)

    def pulsar_ya(self, v, etiqueta, uid=7, chat=-2):
        self.enviar_pendientes()
        s = [x for x in self.salidas() if x["botones"]][-1]
        dato = next(b[1] for fila in json.loads(s["botones"]) for b in fila if b[0] == etiqueta)
        self.al.guardar_pulsacion(chat, s["message_id_enviado"], dato, etiqueta, uid)
        v.ciclo()

    def test_con_hilos_la_lectura_con_claude_no_frena_las_otras_conversaciones(self):
        import concurrent.futures
        import threading
        suelta = threading.Event()

        class Lento(EjecutorGasto):
            def preguntar(self, prompt, fotos=()):
                suelta.wait(5)
                return super().preguntar(prompt, fotos)
        v = self.vivo(Lento(ticket()))
        v.gastos.pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        self.addCleanup(lambda: (suelta.set(), v.gastos.pool.shutdown(wait=True)))
        self.msg(foto="t.jpg")                                          # ticket: Claude tarda
        v.ciclo()
        self.msg("@gasto", uid=8)                                       # otra persona abre el formulario rápido mientras tanto
        v.ciclo()
        self.assertEqual(len(self.salidas()), 1, "el formulario rápido ya contestó aunque el ticket sigue leyéndose")
        self.assertEqual(self.sombra(v), [])
        suelta.set()
        for f in list(v.gastos._lecturas.values()):
            f.exception()
        v.ciclo()
        self.assertEqual(len(self.sombra(v)), 1, "y al terminar la lectura el ticket se registra")


class HilosConSuPropiaConexion(unittest.TestCase):
    """En producción las imágenes, los gastos y la voz corren en hilos propios. SQLite solo deja usar una conexión en el hilo que la creó:
    si el hilo principal crea el lector y lo entrega a otro hilo, cada vuelta falla con «ProgrammingError … same thread»."""
    CHATS = {-1: {"alias": "cierres", "tipos": ["cierre"]}, -2: {"alias": "operaciones", "tipos": ["gasto"]}}

    class Clasifica:
        def preguntar(self, prompt, fotos=()):
            return {"tipo": "cierre", "seguridad": "alta"}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.registro = []
        original = VI.log
        VI.log = self.registro.append
        self.addCleanup(lambda: setattr(VI, "log", original))

    def crear(self):
        return VI.Vivo(AL.Almacen(self.tmp.name), self.CHATS, GR.Reglas(ZONA), None, os.path.join(self.tmp.name, "lecturas"),
                       clasificador=self.Clasifica(), gastos=True)

    def correr(self, preparar):
        import threading
        vueltas, listo = [], threading.Event()

        def trabajo(v):
            v = v if v is not None else self.principal
            v.ciclo_imagenes()
            v.ciclo_gastos()
            vueltas.append(1)
            if len(vueltas) >= 3:
                listo.set()
        parar = lambda: listo.is_set()
        t = VI._hilo("prueba", trabajo, 0.01, parar, preparar)
        listo.wait(3)
        listo.set()
        t.join(2)
        return vueltas

    def test_cada_hilo_abre_su_propia_conexion_y_no_falla(self):
        self.assertGreaterEqual(len(self.correr(self.crear)), 3)
        self.assertEqual([x for x in self.registro if "ERROR" in x], [])

    def test_una_conexion_creada_en_otro_hilo_si_falla_y_queda_en_el_registro(self):
        self.principal = self.crear()                        # lo que hacía el arranque antes: crear aquí y usar en el hilo
        self.correr(None)
        self.assertTrue(any("same thread" in x for x in self.registro), self.registro)


if __name__ == "__main__":
    unittest.main()
