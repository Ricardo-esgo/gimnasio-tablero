"""Valores por omisión, claves guardadas, lanzador por SERVICIO y revisión de salud."""
import datetime
import os
os.environ.setdefault("LOGS_ARCHIVO", "false")   # las pruebas no escriben en <datos>/logs (la de logs lo enciende con una carpeta temporal)
import stat
import tempfile
import unittest
from unittest import mock

import arranque
import config as CF
import salud
import secretos as SE
from lector_ia import vivo as VI
from lector_tg import almacen as AL
from lector_tg import receptor as RE


class Config(unittest.TestCase):
    def test_vacio_o_espacios_es_como_no_definida(self):
        e = {"A": "", "B": "   ", "C": "x"}
        self.assertEqual((CF.texto("A", "d", e), CF.texto("B", "d", e), CF.texto("C", "d", e), CF.texto("Z", "d", e)), ("d", "d", "x", "d"))

    def test_si_no(self):
        e = {"A": "Sí", "B": "no", "C": "", "D": "quizá"}
        self.assertEqual((CF.si("A", False, e), CF.si("B", True, e), CF.si("C", True, e), CF.si("D", True, e), CF.si("Z", False, e)), (True, False, True, True, False))

    def test_numero(self):
        self.assertEqual(CF.numero("A", 30.0, {"A": ""}), 30.0)
        self.assertEqual(CF.numero("A", 30.0, {"A": "0.5"}), 0.5)
        self.assertEqual(CF.numero("A", 8080, {"A": "9000"}, tipo=int), 9000)
        with self.assertRaises(SystemExit):
            CF.numero("A", 1, {"A": "mucho"})

    def test_valores_por_omision_del_tablero_sin_variables(self):
        for nombre in ("DB_DIR", "DB_FILE", "SESSION_MINUTOS", "COOKIE_SECURE", "RESPALDO_HORAS", "RESPALDOS_CONSERVAR", "EXCEL_INICIAL", "PORT"):
            self.assertEqual(CF.texto(nombre, "d", {}), "d")
        self.assertTrue(CF.si("COOKIE_SECURE", True, {}))                    # la cookie Secure es lo normal; solo se apaga a propósito
        self.assertFalse(CF.si("COOKIE_SECURE", True, {"COOKIE_SECURE": "false"}))


class InterruptoresAutomaticos(unittest.TestCase):
    """PAGOS_AUTOMATICOS y RECORDATORIOS_AUTOMATICOS: encendidos por omisión; solo un «false» (o equivalente) los apaga."""

    def test_por_omision_estan_encendidos(self):
        for nombre in ("PAGOS_AUTOMATICOS", "RECORDATORIOS_AUTOMATICOS"):
            self.assertTrue(CF.si(nombre, True, {}), nombre)
            self.assertTrue(CF.si(nombre, True, {nombre: ""}), nombre)
            self.assertTrue(CF.si(nombre, True, {nombre: "true"}), nombre)
            self.assertFalse(CF.si(nombre, True, {nombre: "false"}), nombre)

    def test_el_servidor_los_lee_encendidos_por_omision(self):
        import re
        fuente = open(os.path.join(os.path.dirname(__file__), "servidor.py"), encoding="utf8").read()
        self.assertRegex(fuente, r'PAGOS_AUTOMATICOS\s*=\s*CF\.si\("PAGOS_AUTOMATICOS",\s*True\)')


class Secretos(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_crea_guarda_y_reutiliza(self):
        v1, o1 = SE.asegurar(self.tmp, "API_TOKEN_ESCRITURA")
        v2, o2 = SE.asegurar(self.tmp, "API_TOKEN_ESCRITURA")
        self.assertEqual((o1, o2, v1), ("nueva", "archivo", v2))
        self.assertGreaterEqual(len(v1), 40)
        self.assertEqual(stat.S_IMODE(os.stat(SE.ruta(self.tmp, "API_TOKEN_ESCRITURA")).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(SE.ruta(self.tmp, "API_TOKEN_ESCRITURA"))).st_mode), 0o700)

    def test_el_entorno_manda(self):
        self.assertEqual(SE.asegurar(self.tmp, "SESSION_SECRET", " mia "), ("mia", "entorno"))
        self.assertFalse(os.path.exists(SE.ruta(self.tmp, "SESSION_SECRET")))

    def test_claves_distintas_entre_si(self):
        a = SE.asegurar(self.tmp, "API_TOKEN_ESCRITURA")[0]
        b = SE.asegurar(self.tmp, "API_TOKEN_LECTURA")[0]
        self.assertNotEqual(a, b)

    def test_esperar_la_encuentra_cuando_aparece_y_se_rinde_si_no(self):
        pasos = []

        def dormir(_):
            pasos.append(1)
            if len(pasos) == 2:
                SE.asegurar(self.tmp, "API_TOKEN_ESCRITURA", "")      # el tablero la crea mientras se espera
        v = SE.esperar(self.tmp, "API_TOKEN_ESCRITURA", segundos=60, dormir=dormir, log=lambda m: None)
        self.assertNotEqual(v, "")
        vacio = tempfile.mkdtemp()
        self.assertEqual(SE.esperar(vacio, "API_TOKEN_ESCRITURA", segundos=0, dormir=lambda s: None, log=lambda m: None), "")


class Lanzador(unittest.TestCase):
    def lanzar(self, entorno):
        llamadas = []
        arranque.principal(entorno, ejecutar=lambda prog, args: llamadas.append((prog, args)))
        return llamadas[0][1]

    def test_sin_variable_es_el_tablero(self):
        self.assertEqual(self.lanzar({}), ["python", "servidor.py"])
        self.assertEqual(self.lanzar({"SERVICIO": ""}), ["python", "servidor.py"])

    def test_cada_servicio_arranca_lo_suyo(self):
        self.assertEqual(self.lanzar({"SERVICIO": "telegram"}), ["python", "-m", "lector_tg"])
        self.assertEqual(self.lanzar({"SERVICIO": " IA "}), ["python", "-m", "lector_ia", "--vivo"])
        self.assertEqual(self.lanzar({"SERVICIO": "dns"}), ["python", "dns_inicial.py"])

    def test_valor_no_valido_dice_cuales_hay(self):
        with self.assertRaises(SystemExit) as c:
            self.lanzar({"SERVICIO": "whatsapp"})
        self.assertIn("tablero, telegram, ia, dns", str(c.exception))

    def test_zona_horaria_por_omision_y_respeta_la_del_compose(self):
        e = {}
        self.lanzar(e)
        self.assertEqual(e["TZ"], "America/Mexico_City")
        e = {"TZ": "America/Tijuana"}
        self.lanzar(e)
        self.assertEqual(e["TZ"], "America/Tijuana")

    def test_home_de_la_lectura(self):
        datos = tempfile.mkdtemp()
        e = {"SERVICIO": "ia", "DB_DIR": datos, "HOME": "/no/existe/ni/se/puede/escribir"}
        self.lanzar(e)
        self.assertEqual(e["HOME"], os.path.join(datos, "lector_ia", "home"))
        self.assertTrue(os.path.isdir(e["HOME"]))
        propio = tempfile.mkdtemp()
        e = {"SERVICIO": "ia", "DB_DIR": datos, "HOME": propio}
        self.lanzar(e)
        self.assertEqual(e["HOME"], propio)                                  # un HOME que sí se puede escribir se respeta
        e = {"SERVICIO": "telegram", "DB_DIR": datos, "HOME": "/no/existe"}
        self.lanzar(e)
        self.assertEqual(e["HOME"], "/no/existe")                            # solo la lectura con Claude lo necesita


class Salud(unittest.TestCase):
    def setUp(self):
        self.datos = tempfile.mkdtemp()

    def test_servicio_desconocido_o_tablero_apagado_no_esta_sano(self):
        self.assertFalse(salud.revisar({"SERVICIO": "otro"}))
        self.assertFalse(salud.revisar({"SERVICIO": "tablero", "PORT": "1"}))

    def test_telegram_mira_su_latido(self):
        e = {"SERVICIO": "telegram", "DB_DIR": self.datos}
        self.assertFalse(salud.revisar(e))
        os.makedirs(os.path.join(self.datos, "telegram"))
        open(os.path.join(self.datos, "telegram", "vivo"), "w").close()
        self.assertTrue(salud.revisar(e))

    def test_ia_mira_el_latido_de_la_lectura(self):
        e = {"SERVICIO": "ia", "DB_DIR": self.datos}
        self.assertFalse(salud.revisar(e))
        AL.Almacen(os.path.join(self.datos, "telegram")).latido_lectura()
        self.assertTrue(salud.revisar(e))


class AmbienteYModo(unittest.TestCase):
    def test_ambiente_produccion_por_omision(self):
        self.assertFalse(RE.es_qa({}))
        self.assertFalse(RE.es_qa({"TG_AMBIENTE": ""}))
        self.assertFalse(RE.es_qa({"TG_AMBIENTE": "produccion"}))
        self.assertTrue(RE.es_qa({"TG_AMBIENTE": " QA "}))

    def probar(self, entorno):
        """Arranca la lectura en vivo sin dejarla correr y devuelve (modo, token que usó la API)."""
        capturado = {}

        class ApiFalsa:
            def __init__(self, url, token):
                self.url = url
                capturado["api"] = (url, token)
        with mock.patch.object(VI, "ApiKpis", ApiFalsa), mock.patch.object(VI, "Vivo") as vivo, mock.patch.object(VI, "log", lambda m: None):
            VI.correr(entorno, parar=lambda: True)
        return vivo.call_args, capturado.get("api")

    def base(self, **extra):
        e = {"DB_DIR": tempfile.mkdtemp(), "IA_VOZ": "no"}
        e.update(extra)
        return e

    def test_modo_real_por_omision_con_la_clave_que_guardo_el_tablero(self):
        e = self.base()
        clave, _ = SE.asegurar(e["DB_DIR"], "API_TOKEN_ESCRITURA")
        args, api = self.probar(e)
        self.assertEqual(args.args[5], "real")
        self.assertEqual(api, ("http://tablero:8080", clave))

    def test_la_clave_del_compose_manda_sobre_el_archivo(self):
        e = self.base(API_TOKEN="del-compose", API_URL="http://otro:9000")
        SE.asegurar(e["DB_DIR"], "API_TOKEN_ESCRITURA")
        self.assertEqual(self.probar(e)[1], ("http://otro:9000", "del-compose"))

    def test_modo_sombra_no_necesita_clave(self):
        args, api = self.probar(self.base(IA_MODO="sombra"))
        self.assertEqual((args.args[5], api), ("sombra", None))

    def test_sin_clave_y_sin_tablero_avisa_que_hacer(self):
        with mock.patch.object(SE, "esperar", lambda *a, **k: ""):
            with self.assertRaises(SystemExit) as c:
                self.probar(self.base())
        self.assertIn("clave de escritura", str(c.exception))


if __name__ == "__main__":
    unittest.main()
