"""Pruebas del engrane: log en archivo (logs.py), Salud del sistema (salud_sistema.py) y Acerca de (acerca.py)."""
import datetime
import os
os.environ.setdefault("LOGS_ARCHIVO", "false")   # las pruebas no escriben en <datos>/logs; las de este archivo pasan su propio entorno
import re
import sqlite3
import tempfile
import time
import unittest

import acerca
import bd as BD
import logs as LG
import salud_sistema as SS
from lector_tg import almacen as AL


def entorno(carpeta, **extra):
    return dict({"DB_DIR": carpeta, "LOGS_ARCHIVO": "true"}, **extra)


def poner(ruta, contenido="x", modo="w"):
    with open(ruta, modo) as f:
        f.write(contenido)


def todo_el_log(carpeta):
    """Todo lo que hay escrito en <carpeta>/logs, junto."""
    raiz = os.path.join(carpeta, "logs")
    salida = []
    for nombre in sorted(os.listdir(raiz)):
        with open(os.path.join(raiz, nombre)) as f:
            salida.append(f.read())
    return "".join(salida)


def sello(t=None):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


class ArchivoDeLog(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.env = entorno(self.dir)
        LG._estado.update(ruta=None, dia=None, tam=0, lleno=False, fallo_hasta=0.0, limpiado=None)

    def test_escribe_y_lee_en_orden_con_el_servicio(self):
        LG.anotar("tablero", f"{sello(1000)} uno", self.env, ahora=1000)
        LG.anotar("tablero", f"{sello(1005)} dos", self.env, ahora=1005)
        r = LG.leer(("tablero",), entorno=self.env)
        self.assertEqual([x["texto"] for x in r["lineas"]], ["uno", "dos"])
        self.assertEqual(r["lineas"][0]["servicio"], "tablero")
        self.assertTrue(os.path.exists(os.path.join(self.dir, "logs", "tablero-" + time.strftime("%Y-%m-%d", time.localtime(1000)) + ".log")))

    def test_mezcla_los_servicios_por_hora(self):
        LG.anotar("telegram", f"{sello(2000)} b", self.env, ahora=2000)
        LG.anotar("tablero", f"{sello(1000)} a", self.env, ahora=1000)
        LG.anotar("ia", f"{sello(3000)} c", self.env, ahora=3000)
        self.assertEqual([x["texto"] for x in LG.leer(entorno=self.env)["lineas"]], ["a", "b", "c"])
        self.assertEqual([x["texto"] for x in LG.leer(("ia",), entorno=self.env)["lineas"]], ["c"])

    def test_niveles_filtro_y_busqueda(self):
        for i, t in enumerate(("todo bien", "AVISO: algo raro", "ERROR: se cayó", "login fallido para 'x'")):
            LG.anotar("tablero", f"{sello(1000 + i)} {t}", self.env, ahora=1000 + i)
        self.assertEqual([x["nivel"] for x in LG.leer(entorno=self.env)["lineas"]], ["info", "aviso", "error", "aviso"])
        self.assertEqual(len(LG.leer(filtro="aviso", entorno=self.env)["lineas"]), 3)           # avisos y errores
        self.assertEqual([x["texto"] for x in LG.leer(filtro="error", entorno=self.env)["lineas"]], ["ERROR: se cayó"])
        self.assertEqual([x["texto"] for x in LG.leer(buscar="RARO", entorno=self.env)["lineas"]], ["AVISO: algo raro"])

    def test_limita_la_cantidad_y_avisa_que_hay_mas(self):
        for i in range(30):
            LG.anotar("tablero", f"{sello(1000 + i)} l{i}", self.env, ahora=1000 + i)
        r = LG.leer(cuantas=10, entorno=self.env)
        self.assertEqual([x["texto"] for x in r["lineas"]][-1], "l29")
        self.assertEqual((len(r["lineas"]), r["recortado"]), (10, True))

    def test_una_linea_con_saltos_sigue_siendo_una_entrada(self):
        LG.anotar("ia", f"{sello(1000)} ERROR: falló\nTraceback (most recent call last):\n  File x", self.env, ahora=1000)
        r = LG.leer(("ia",), entorno=self.env)["lineas"]
        self.assertEqual(len(r), 1)
        self.assertIn("Traceback", r[0]["texto"])
        self.assertEqual(r[0]["nivel"], "error")

    def test_tapa_claves_antes_de_escribir(self):
        LG.anotar("telegram", f"{sello(1000)} GET https://api.telegram.org/bot123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw/getUpdates", self.env, ahora=1000)
        LG.anotar("tablero", f"{sello(1001)} Authorization: Bearer abcdef1234567890 y token=supersecreto123", self.env, ahora=1001)
        LG.anotar("ia", f"{sello(1002)} sk-ant-oat01-abcdefghijklmnop", self.env, ahora=1002)
        crudo = todo_el_log(self.dir)
        for secreto in ("AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw", "abcdef1234567890", "supersecreto123", "abcdefghijklmnop"):
            self.assertNotIn(secreto, crudo)

    def test_apagado_no_escribe(self):
        self.assertFalse(LG.anotar("tablero", f"{sello(1)} x", entorno(self.dir, LOGS_ARCHIVO="false"), ahora=1))
        self.assertFalse(LG.marcar_inicio("tablero", entorno(self.dir, LOGS_ARCHIVO="false")))
        self.assertFalse(os.path.exists(os.path.join(self.dir, "logs")))

    def test_servicio_desconocido_no_escribe(self):
        self.assertFalse(LG.anotar("../../etc/passwd", "x", self.env, ahora=1))
        self.assertEqual(LG.leer(("../../etc",), entorno=self.env)["lineas"], [])

    def test_si_el_disco_falla_no_rompe_nada(self):
        archivo = os.path.join(self.dir, "es-un-archivo")
        poner(archivo, "")
        self.assertFalse(LG.anotar("tablero", f"{sello(1)} x", entorno(archivo), ahora=1))     # DB_DIR es un archivo: no se puede crear logs/
        self.assertFalse(LG.anotar("tablero", f"{sello(2)} y", entorno(archivo), ahora=2))     # y no insiste en cada línea (espera 60 s)
        self.assertFalse(LG.marcar_inicio("tablero", entorno(archivo)))

    def test_tope_diario_se_anota_una_vez_y_no_se_escribe_mas(self):
        env = entorno(self.dir, LOG_MAX_MB="0.0002")      # unos 200 bytes
        for i in range(20):
            LG.anotar("tablero", f"{sello(1000 + i)} línea número {i} con algo de texto", env, ahora=1000 + i)
        textos = [x["texto"] for x in LG.leer(("tablero",), entorno=env, cuantas=100)["lineas"]]
        self.assertTrue(any("llegó a su tope" in t for t in textos))
        self.assertEqual(sum("llegó a su tope" in t for t in textos), 1)
        self.assertLess(len(textos), 20)

    def test_borra_los_archivos_con_mas_de_log_dias(self):
        raiz = os.path.join(self.dir, "logs")
        os.makedirs(raiz)
        viejo, reciente = os.path.join(raiz, "tablero-2026-01-01.log"), os.path.join(raiz, "tablero-2026-11-30.log")
        for r in (viejo, reciente):
            poner(r, "x\n")
        ahora = time.time()
        os.utime(viejo, (ahora - 20 * 86400,) * 2)
        os.utime(reciente, (ahora - 2 * 86400,) * 2)
        LG.anotar("tablero", f"{sello()} hoy", self.env, ahora=ahora)
        self.assertFalse(os.path.exists(viejo))
        self.assertTrue(os.path.exists(reciente))

    def test_marca_de_inicio(self):
        self.assertIsNone(LG.inicio("tablero", self.env))
        self.assertTrue(LG.marcar_inicio("tablero", self.env, ahora=1234))
        self.assertEqual(LG.inicio("tablero", self.env), 1234)
        self.assertFalse(LG.marcar_inicio("otro", self.env))

    def test_el_log_del_tablero_no_guarda_la_clave_que_muestra_al_crearla(self):
        import servidor as S
        viejo = os.environ.get("DB_DIR")
        os.environ.update(DB_DIR=self.dir, LOGS_ARCHIVO="true")
        self.addCleanup(lambda: (os.environ.__setitem__("DB_DIR", viejo) if viejo else os.environ.pop("DB_DIR", None), os.environ.__setitem__("LOGS_ARCHIVO", "false")))
        S.log("clave nueva: ABCDEFGH-secreto", archivo=False)
        S.log("sin secretos")
        crudo = todo_el_log(self.dir)
        self.assertIn("sin secretos", crudo)
        self.assertNotIn("ABCDEFGH-secreto", crudo)


class SaludDelSistema(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.ruta = os.path.join(self.dir, "kpis.db")
        BD.iniciar(self.ruta)
        self.con = BD.conectar(self.ruta)
        self.ahora = time.time()
        self.hoy = datetime.date.fromtimestamp(self.ahora)
        self.resp = os.path.join(self.dir, "respaldos")
        self.cfg = {"pagos_activos": True, "respaldo_horas": 24.0, "respaldos_conservar": 14}
        self.addCleanup(self.con.close)
        self.almacenes = []
        self.addCleanup(lambda: [a.con.close() for a in self.almacenes])

    def tg(self):
        carpeta = os.path.join(self.dir, "telegram")
        os.makedirs(carpeta, exist_ok=True)
        al = AL.Almacen(carpeta)
        self.almacenes.append(al)
        return al

    def reunir(self):
        return SS.reunir(self.con, self.ruta, self.dir, self.resp, self.cfg, self.ahora - 3600, self.ahora)

    def estados(self, d):
        return {s["id"]: s["estado"] for s in d["servicios"]}

    def test_sin_telegram_ni_lectura_aparecen_sin_datos_no_como_falla(self):
        d = self.reunir()
        self.assertEqual(self.estados(d), {"tablero": "ok", "telegram": "sin_datos", "ia": "sin_datos"})
        self.assertEqual(d["telegram"]["estado"], "sin_datos")
        self.assertFalse([p for p in d["puntos"] if p["donde"] in ("Receptor de Telegram", "Lectura con Claude", "Telegram")])

    def test_receptor_por_la_edad_de_su_latido(self):
        al = self.tg()
        vivo = os.path.join(self.dir, "telegram", "vivo")
        for edad, esperado in ((10, "ok"), (300, "aviso"), (900, "error")):
            poner(vivo)
            os.utime(vivo, (self.ahora - edad,) * 2)
            self.assertEqual(self.estados(self.reunir())["telegram"], esperado, edad)

    def test_lectura_por_su_latido_en_la_base_de_telegram(self):
        al = self.tg()
        for edad, esperado in ((30, "ok"), (1000, "aviso"), (4000, "error")):
            al.latido_lectura(datetime.datetime.fromtimestamp(self.ahora - edad, datetime.timezone.utc))
            self.assertEqual(self.estados(self.reunir())["ia"], esperado, edad)

    def test_horas_en_linea_salen_de_la_marca_de_inicio(self):
        LG.marcar_inicio("tablero", {"DB_DIR": self.dir, "LOGS_ARCHIVO": "true"}, ahora=self.ahora - 7200)
        s = {x["id"]: x for x in self.reunir()["servicios"]}
        self.assertAlmostEqual(s["tablero"]["en_linea_seg"], 7200, delta=2)

    def test_registros_por_revisar(self):
        self.assertEqual(self.reunir()["revision"]["estado"], "ok")
        ayer = (self.hoy - datetime.timedelta(days=1)).isoformat()
        self.con.execute("INSERT INTO ingresos(fecha,turno,personal,mem_efectivo,estado) VALUES(?,?,?,?,?)", (ayer, "M", "A", 10, "rojo"))
        self.con.execute("INSERT INTO egresos(fecha,personal,tipo,efectivo,estado) VALUES(?,?,?,?,?)", (ayer, "A", "Insumos", 10, "amarillo"))
        r = self.reunir()["revision"]
        self.assertEqual((r["estado"], r["rojos"], r["amarillos"]), ("ok", 1, 1))                  # pocos y recientes: dentro del plazo
        viejo = (self.hoy - datetime.timedelta(days=4)).isoformat()
        self.con.execute("UPDATE ingresos SET fecha=?", (viejo,))
        self.assertEqual(self.reunir()["revision"]["estado"], "aviso")
        viejo = (self.hoy - datetime.timedelta(days=9)).isoformat()
        self.con.execute("UPDATE ingresos SET fecha=?", (viejo,))
        r = self.reunir()
        self.assertEqual(r["revision"]["estado"], "error")
        self.assertEqual(r["general"], "error")
        self.assertIn("Registros por revisar", [p["donde"] for p in r["puntos"]])
        self.con.execute("UPDATE ingresos SET revisado=1")                                          # aprobados: ya no cuentan
        self.assertEqual(self.reunir()["revision"]["rojos"], 0)

    def test_telegram_pendientes_salida_y_errores(self):
        al = self.tg()
        self.assertEqual(self.reunir()["telegram"]["estado"], "ok")
        viejo = AL.iso(datetime.datetime.fromtimestamp(self.ahora - 3 * 3600, datetime.timezone.utc))
        al.con.execute("INSERT INTO mensajes(chat_id,message_id,grupo,update_id,enviado_utc,enviado_local,texto,recibido_utc) VALUES(1,1,'g',1,?,?, 'hola',?)", (viejo, viejo, viejo))
        t = self.reunir()["telegram"]
        self.assertEqual((t["estado"], t["pendientes"]), ("aviso", 1))
        al.con.execute("UPDATE mensajes SET procesado=1")
        al.encolar_salida("operaciones", "aviso")
        al.con.execute("UPDATE salida SET creado_utc=?", (AL.iso(datetime.datetime.fromtimestamp(self.ahora - 3600, datetime.timezone.utc)),))
        t = self.reunir()["telegram"]
        self.assertEqual((t["estado"], t["salida_pendiente"]), ("error", 1))
        al.marcar_salida(1, error="sin red")
        t = self.reunir()["telegram"]
        self.assertEqual((t["estado"], t["salida_errores"]), ("aviso", 1))
        al.con.execute("INSERT INTO registro_errores(chat_id,message_id,estado,creado_utc,actualizado_utc) VALUES(1,1,'error','x','x')")
        self.assertEqual(self.reunir()["telegram"]["estado"], "error")

    def test_chats_con_su_ultimo_mensaje(self):
        al = self.tg()
        al.chat_visto(-100, "Cierres", "supergroup")
        ts = AL.iso(datetime.datetime.fromtimestamp(self.ahora - 600, datetime.timezone.utc))
        al.con.execute("INSERT INTO mensajes(chat_id,message_id,grupo,update_id,enviado_utc,enviado_local,texto,recibido_utc,procesado) VALUES(-100,1,'g',1,?,?, 'x',?,1)", (ts, ts, ts))
        c = self.reunir()["telegram"]["chats"]
        self.assertEqual((c[0]["titulo"], c[0]["mensajes"]), ("Cierres", 1))
        self.assertAlmostEqual(c[0]["ultima_seg"] if "ultima_seg" in c[0] else c[0]["ultimo_seg"], 600, delta=3)

    def test_pagos_automaticos(self):
        self.assertEqual(self.reunir()["pagos"]["estado"], "ok")
        self.cfg["pagos_activos"] = False
        self.assertEqual(self.reunir()["pagos"]["estado"], "aviso")
        self.cfg["pagos_activos"] = True
        hoy = self.hoy.isoformat()
        self.con.execute("INSERT INTO pagos_automaticos(clave,origen,descripcion,fecha_pago,estado,intentos) VALUES('a','nomina','x',?, 'pendiente',1)", (hoy,))
        self.assertEqual(self.reunir()["pagos"]["estado"], "aviso")
        self.con.execute("UPDATE pagos_automaticos SET estado='abandonado'")
        self.assertEqual(self.reunir()["pagos"]["estado"], "error")
        self.con.execute("UPDATE pagos_automaticos SET estado='generado'")
        self.con.execute("INSERT OR REPLACE INTO ajustes(clave,valor) VALUES('pagos_ultima_corrida',?)", ((self.hoy - datetime.timedelta(days=5)).isoformat(),))
        self.assertEqual(self.reunir()["pagos"]["estado"], "aviso")                               # no corre hace 5 días

    def test_respaldos(self):
        self.assertEqual(self.reunir()["respaldos"]["estado"], "aviso")                            # todavía no hay
        os.makedirs(self.resp)
        for edad, esperado in ((3600, "ok"), (60 * 3600, "aviso"), (120 * 3600, "error")):
            ruta = os.path.join(self.resp, "kpis-20261201-000000-00.db")
            poner(ruta, b"x" * 100, "wb")
            os.utime(ruta, (self.ahora - edad,) * 2)
            r = self.reunir()["respaldos"]
            self.assertEqual(r["estado"], esperado, edad)
        self.assertEqual((r["cuantos"], r["tamano"]), (1, 100))
        self.cfg["respaldo_horas"] = 0
        self.assertEqual(self.reunir()["respaldos"]["estado"], "aviso")

    def test_disco(self):
        class U:
            def __init__(self, total, free):
                self.total, self.free, self.used = total, free, total - free
        original = SS.shutil.disk_usage
        self.addCleanup(setattr, SS.shutil, "disk_usage", original)
        for libre_pct, esperado in ((50, "ok"), (8, "aviso"), (3, "error")):
            SS.shutil.disk_usage = lambda _r, p=libre_pct: U(100 * 1024 ** 3, p * 1024 ** 3)
            self.assertEqual(self.reunir()["disco"]["estado"], esperado, libre_pct)
        SS.shutil.disk_usage = lambda _r: U(10 * 1024 ** 3, 300 * 1024 ** 2)                       # 3 % y menos de 500 MB
        self.assertEqual(self.reunir()["disco"]["estado"], "error")

    def test_el_estado_general_es_el_peor_y_los_puntos_van_ordenados(self):
        os.makedirs(self.resp)
        d = self.reunir()                                                                          # sin respaldos: aviso
        self.assertEqual((d["general"], [p["nivel"] for p in d["puntos"]]), ("aviso", ["aviso"]))
        vivo = os.path.join(self.dir, "telegram", "vivo")
        self.tg()
        poner(vivo)
        os.utime(vivo, (self.ahora - 5000,) * 2)
        d = self.reunir()
        self.assertEqual(d["general"], "error")
        self.assertEqual(d["puntos"][0]["nivel"], "error")

    def test_no_expone_ningun_secreto(self):
        d = self.reunir()
        d["config"] = {"api_escritura": True}
        self.assertNotRegex(str(d), r"[A-Fa-f0-9]{40,}")


class AcercaDe(unittest.TestCase):
    def test_la_fecha_del_paquete_es_una_fecha_completa_con_desfase(self):
        """Regla de trabajo: en cada paquete se actualiza PAQUETE_FECHA. Aquí solo se vigila que siga siendo una fecha y hora válidas."""
        self.assertTrue(acerca.paquete_valido(), acerca.PAQUETE_FECHA)
        self.assertFalse(acerca.paquete_valido("2026-12-02"))
        self.assertFalse(acerca.paquete_valido("ayer"))
        self.assertRegex(acerca.PAQUETE_FECHA, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$")

    def test_el_diagrama_es_un_svg_valido_con_los_terceros_marcados(self):
        import xml.dom.minidom
        svg = acerca.diagrama()
        xml.dom.minidom.parseString(svg)
        for nombre in ("Telegram", "Claude", "Uptime Kuma", "GitHub", "Tablero", "Receptor de Telegram", "Lectura con Claude", "/datos"):
            self.assertIn(nombre, svg)
        self.assertEqual(svg.count("servicio de terceros"), 2)
        self.assertNotIn("<script", svg.lower())

    def test_datos(self):
        d = tempfile.mkdtemp()
        LG.marcar_inicio("tablero", {"DB_DIR": d, "LOGS_ARCHIVO": "true"}, ahora=1000)
        r = acerca.datos(d, "abc1234", "2026-12-02T10:00:00Z", "produccion", 3, 500, ahora=1000 + 7200)
        self.assertEqual((r["version"], r["ambiente"], r["esquema"]), ("abc1234", "produccion", 3))
        self.assertTrue(r["publicacion"].startswith("2026-12-02T10:00:00"))
        self.assertEqual({x["id"]: x["horas"] for x in r["en_linea"]}, {"tablero": 2.0, "telegram": None, "ia": None})
        self.assertEqual(r["leyenda"], "Ricardo españa powered by Claude pro")
        self.assertFalse(r["manual"]["existe"])
        self.assertIn("Telegram", r["descripcion"])
        self.assertEqual(acerca.datos(d, "", "", "qa", 3, 500)["publicacion"], None)

    def test_manual_siempre_con_ese_nombre_en_la_carpeta_de_datos(self):
        d = tempfile.mkdtemp()
        self.assertEqual(acerca.MANUAL, "manual.pdf")
        poner(os.path.join(d, "Manual.PDF"), b"%PDF-1.4", "wb")
        self.assertFalse(acerca.manual(d)["existe"])                   # otro nombre no cuenta
        poner(os.path.join(d, "manual.pdf"), b"%PDF-1.4", "wb")
        m = acerca.manual(d)
        self.assertEqual((m["existe"], m["tamano"]), (True, 8))

    def test_la_descripcion_cabe_en_un_parrafo(self):
        self.assertNotIn("\n", acerca.DESCRIPCION)
        self.assertLess(len(acerca.DESCRIPCION.split()), 200)


if __name__ == "__main__":
    unittest.main()
