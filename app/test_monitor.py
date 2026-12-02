import datetime
import os
os.environ.setdefault("LOGS_ARCHIVO", "false")   # las pruebas no escriben en <datos>/logs (la de logs lo enciende con una carpeta temporal)
import tempfile
import unittest

import monitor as MO
from lector_ia import vivo as VI
from lector_tg import almacen as AL


class Respuesta:
    def __init__(self, status=200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Red:
    """Un «urlopen» de mentira: anota las direcciones y responde lo que se le programe."""
    def __init__(self, resultados):
        self.resultados, self.urls = list(resultados), []

    def __call__(self, url, timeout=None):
        self.urls.append(url)
        r = self.resultados.pop(0) if self.resultados else 200
        if isinstance(r, Exception):
            raise r
        return Respuesta(r)


URL = "https://kuma.ejemplo.ts.net/api/push/CLAVE-SECRETA?status=up&msg=OK&ping="


class Avisos(unittest.TestCase):
    def setUp(self):
        self.log = []
        self.estado = {}

    def latir(self, salud, red):
        return MO.latir(URL, salud, self.estado, self.log.append, red)

    def test_sano_avisa_y_no_escribe_la_clave_en_el_log(self):
        red = Red([200])
        self.assertTrue(self.latir(lambda: True, red))
        self.assertEqual(red.urls, [URL])
        self.assertNotIn("CLAVE-SECRETA", " ".join(self.log))

    def test_no_sano_no_avisa_y_lo_anota_una_sola_vez(self):
        red = Red([])
        for _ in range(3):
            self.assertFalse(self.latir(lambda: False, red))
        self.assertEqual(red.urls, [])
        self.assertEqual(len(self.log), 1)

    def test_si_la_revision_falla_no_avisa(self):
        def mala():
            raise OSError("sin disco")
        red = Red([])
        self.assertFalse(self.latir(mala, red))
        self.assertEqual(red.urls, [])

    def test_recupera_y_reanuda(self):
        red = Red([200])
        self.latir(lambda: False, red)
        self.assertTrue(self.latir(lambda: True, red))
        self.assertTrue(any("volvió a estar sano" in x for x in self.log))

    def test_monitor_caido_se_anota_una_vez_y_se_sigue_intentando(self):
        red = Red([OSError("sin ruta"), OSError("sin ruta"), 200])
        self.assertFalse(self.latir(lambda: True, red))
        self.assertFalse(self.latir(lambda: True, red))
        self.assertEqual(len([x for x in self.log if "no recibió el aviso" in x]), 1)
        self.assertTrue(self.latir(lambda: True, red))
        self.assertTrue(any("volvió a responder" in x for x in self.log))
        self.assertNotIn("CLAVE-SECRETA", " ".join(self.log))

    def test_respuesta_de_error_cuenta_como_fallo(self):
        self.assertFalse(self.latir(lambda: True, Red([500])))


class Arranque(unittest.TestCase):
    def test_sin_url_no_hace_nada(self):
        self.assertIsNone(MO.iniciar({}, lambda: True))
        self.assertIsNone(MO.iniciar({"MONITOR_PUSH_URL": "  "}, lambda: True))

    def test_url_invalida_se_ignora_con_aviso(self):
        log = []
        self.assertIsNone(MO.iniciar({"MONITOR_PUSH_URL": "kuma/api/push/x"}, lambda: True, log.append))
        self.assertIn("http", log[0])

    def test_hilo_avisa_cada_vuelta_y_se_detiene(self):
        red, pausas, veces = Red([]), [], [0]

        def parar():
            veces[0] += 1
            return veces[0] > 3
        t = MO.iniciar({"MONITOR_PUSH_URL": URL, "MONITOR_PUSH_SEG": "5"}, lambda: True, lambda m: None, abrir=red, dormir=pausas.append, parar=parar)
        t.join(5)
        self.assertEqual(len(red.urls), 3)
        self.assertEqual(pausas, [10, 10, 10])                           # el mínimo es 10 s aunque pidan menos


class SaludDeLaLectura(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.entorno = {"DB_DIR": self.tmp.name}
        self.ahora = datetime.datetime(2026, 12, 1, 6, 0, tzinfo=datetime.timezone.utc)

    def test_sin_base_no_esta_sano(self):
        self.assertFalse(VI.salud(self.entorno, ahora=self.ahora))

    def test_sin_latido_no_esta_sano(self):
        AL.Almacen(os.path.join(self.tmp.name, "telegram"))
        self.assertFalse(VI.salud(self.entorno, ahora=self.ahora))

    def test_latido_reciente_si_y_viejo_no(self):
        al = AL.Almacen(os.path.join(self.tmp.name, "telegram"))
        al.latido_lectura(self.ahora - datetime.timedelta(minutes=5))
        self.assertTrue(VI.salud(self.entorno, ahora=self.ahora))
        self.assertFalse(VI.salud(self.entorno, ahora=self.ahora + datetime.timedelta(minutes=20)))


if __name__ == "__main__":
    unittest.main()
