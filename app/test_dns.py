"""Pruebas del paso que crea <datos>/resolv.conf cuando falta: python -m unittest test_dns -v"""
import os
import shutil
import stat
import tempfile
import unittest

import dns_inicial as DNS


class CrearElArchivoQueFalta(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.ruta = os.path.join(self.dir, "resolv.conf")
        self.salida = []
        self.addCleanup(shutil.rmtree, self.dir, True)

    def correr(self):
        return DNS.principal({"DB_DIR": self.dir}, log=self.salida.append)

    def leer(self):
        with open(self.ruta, encoding="utf-8") as f:
            return f.read()

    def test_si_falta_lo_crea_con_el_dns_de_docker_y_los_publicos(self):
        self.assertEqual(self.correr(), 0)
        servidores = [l.split()[1] for l in self.leer().splitlines() if l.startswith("nameserver")]
        self.assertEqual(servidores, ["127.0.0.11", "1.1.1.1", "8.8.8.8"])      # primero el de Docker: sin él no se resuelve «tablero»
        self.assertIn("creé", self.salida[-1])

    def test_queda_legible_para_cualquier_usuario_y_sin_restos(self):
        self.correr()
        self.assertTrue(os.stat(self.ruta).st_mode & stat.S_IROTH)
        self.assertEqual(sorted(os.listdir(self.dir)), ["resolv.conf"])         # no deja el temporal

    def test_si_ya_existe_no_lo_toca_ni_aunque_sea_distinto(self):
        propio = "nameserver 192.168.1.1\n"
        with open(self.ruta, "w") as f:
            f.write(propio)
        antes = os.stat(self.ruta).st_mtime_ns
        self.assertEqual(self.correr(), 0)
        self.assertEqual(self.leer(), propio)
        self.assertEqual(os.stat(self.ruta).st_mtime_ns, antes)
        self.assertIn("ya existe", self.salida[-1])

    def test_un_archivo_vacio_tampoco_se_toca(self):
        open(self.ruta, "w").close()
        self.correr()
        self.assertEqual(self.leer(), "")

    def test_la_carpeta_vacia_que_crea_docker_se_cambia_por_el_archivo(self):
        os.mkdir(self.ruta)
        self.assertEqual(self.correr(), 0)
        self.assertTrue(os.path.isfile(self.ruta))
        self.assertIn("carpeta vacía", self.salida[-1])

    def test_una_carpeta_con_cosas_no_se_borra_y_avisa(self):
        os.mkdir(self.ruta)
        with open(os.path.join(self.ruta, "algo"), "w") as f:
            f.write("x")
        self.assertEqual(self.correr(), 1)
        self.assertTrue(os.path.isfile(os.path.join(self.ruta, "algo")))
        self.assertIn("no está vacía", self.salida[-1])

    def test_sin_permiso_para_escribir_termina_con_1_y_dice_por_que(self):
        if os.geteuid() == 0:
            self.skipTest("como root siempre puede escribir")
        os.chmod(self.dir, 0o500)
        self.addCleanup(os.chmod, self.dir, 0o700)
        self.assertEqual(self.correr(), 1)
        self.assertIn("PUID:PGID", self.salida[-1])

    def test_una_carpeta_de_datos_que_no_existe_termina_con_1(self):
        self.assertEqual(DNS.principal({"DB_DIR": os.path.join(self.dir, "no-existe")}, log=self.salida.append), 1)
        self.assertIn("no pude crear", self.salida[-1])

    def test_correrlo_dos_veces_es_igual_que_una(self):
        self.correr()
        self.correr()
        self.assertIn("ya existe", self.salida[-1])
        self.assertEqual(self.leer(), DNS.CONTENIDO)


if __name__ == "__main__":
    unittest.main()
