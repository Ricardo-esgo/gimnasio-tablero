"""Proceso diario de pagos automáticos: nómina, bono «Meta del mes» y gastos recurrentes."""
import datetime
import os
os.environ.setdefault("LOGS_ARCHIVO", "false")   # las pruebas no escriben en <datos>/logs (la de logs lo enciende con una carpeta temporal)
import tempfile
import unittest

import bd as BD
import datos as D
import pagos
import recurrentes as R

F = datetime.date
H = "a" * 64


class Base(unittest.TestCase):
    def setUp(self):
        self.ruta = os.path.join(tempfile.mkdtemp(), "k.db")
        BD.iniciar(self.ruta)
        self.con = BD.conectar(self.ruta)
        self.con.execute("INSERT INTO usuarios(\"user\",\"pass\",perfil,activo,nomina,dia_pago,bono) VALUES('Ricardo',?,'admin',1,NULL,NULL,NULL),"
                         "('Jeremy',?,'invitado',1,1470,'sábado',500),('Rodolfo',?,'invitado',1,1500,'sábado',NULL),('Inactivo',?,'user',0,900,'sábado',100)",
                         (H, H, H, H))
        self.avisos, self.lineas = [], []

    def tearDown(self):
        self.con.close()

    def correr(self, hoy):
        return pagos.corrida(self.ruta, hoy=hoy, avisar=self.avisos.append, log=self.lineas.append)

    def gastos(self, tipo=None):
        sql = "SELECT fecha, personal, tipo, concepto, efectivo, electronico, revisado, estado FROM egresos" + (" WHERE tipo=?" if tipo else "") + " ORDER BY id"
        return [tuple(r) for r in self.con.execute(sql, (tipo,) if tipo else ())]

    def cierres_noviembre(self, total, revisado=1):
        self.con.execute("INSERT INTO ingresos(fecha,turno,personal,mem_efectivo,revisado) VALUES('2026-11-10','M','Jeremy',?,?)", (total, revisado))


class Nomina(Base):
    def test_se_paga_el_dia_de_pago_y_nace_sin_revisar_en_verde(self):
        r = self.correr(F(2026, 12, 5))                       # sábado
        self.assertEqual(sorted(r["generados"]), ["nomina:Jeremy:2026-12-05", "nomina:Rodolfo:2026-12-05"])
        self.assertEqual(self.gastos("Nómina"), [("2026-12-05", "Jeremy", "Nómina", "Nómina semanal", 1470.0, 0.0, 0, "verde"),
                                                 ("2026-12-05", "Rodolfo", "Nómina", "Nómina semanal", 1500.0, 0.0, 0, "verde")])

    def test_no_paga_a_inactivos_ni_otro_dia(self):
        self.correr(F(2026, 12, 4))                           # viernes
        self.assertEqual(self.gastos(), [])
        self.correr(F(2026, 12, 5))
        self.assertNotIn("Inactivo", [g[1] for g in self.gastos()])

    def test_correr_dos_veces_no_duplica_y_un_gasto_borrado_no_se_recrea(self):
        self.correr(F(2026, 12, 5))
        self.correr(F(2026, 12, 5))
        self.assertEqual(len(self.gastos()), 2)
        self.con.execute("DELETE FROM egresos WHERE personal='Jeremy'")
        self.correr(F(2026, 12, 5))
        self.correr(F(2026, 12, 6))
        self.assertEqual([g[1] for g in self.gastos()], ["Rodolfo"])

    def test_sin_retroactivos_la_primera_vez(self):
        self.correr(F(2026, 12, 6))                           # domingo: el sábado 5 ya pasó
        self.assertEqual(self.gastos(), [])

    def test_alcanza_los_dias_que_no_corrio(self):
        self.correr(F(2026, 12, 2))                           # miércoles
        self.correr(F(2026, 12, 7))                           # lunes: el sábado 5 se pagó aunque ese día no hubo corrida
        self.assertEqual([g[0] for g in self.gastos("Nómina")], ["2026-12-05", "2026-12-05"])

    def test_forma_de_pago_electronica(self):
        pagos.corrida(self.ruta, hoy=F(2026, 12, 5), avisar=self.avisos.append, log=self.lineas.append, forma_nomina="electronico")
        self.assertEqual(self.gastos("Nómina")[0][4:6], (0.0, 1470.0))


class Bono(Base):
    def setUp(self):
        super().setUp()
        self.con.execute("INSERT INTO metas(periodo,meta_ingresos) VALUES('estandar',30000)")

    def test_se_paga_si_se_supero_la_meta_el_primer_sabado(self):
        self.cierres_noviembre(31000)
        self.correr(F(2026, 12, 5))
        bonos = self.gastos("Nómina")
        self.assertIn(("2026-12-05", "Jeremy", "Nómina", "Bono meta del mes", 500.0, 0.0, 0, "verde"), bonos)
        self.assertEqual(len([g for g in bonos if g[3] == "Bono meta del mes"]), 1)      # solo quien tiene bono

    def test_no_se_paga_si_no_se_supero_y_deja_constancia(self):
        self.cierres_noviembre(30000)                         # igual a la meta: no la supera
        self.correr(F(2026, 12, 5))
        self.assertEqual([g for g in self.gastos() if g[3] == "Bono meta del mes"], [])
        self.assertEqual(self.con.execute("SELECT estado FROM pagos_automaticos WHERE clave='bono:Jeremy:2026-11'").fetchone()[0], "omitido")
        self.assertTrue(any("no supera" in l for l in self.lineas))
        self.assertEqual(self.avisos, [])
        self.correr(F(2026, 12, 6))
        self.assertEqual([g for g in self.gastos() if g[3] == "Bono meta del mes"], [])

    def test_la_meta_propia_del_mes_manda_sobre_la_estandar(self):
        self.con.execute("INSERT INTO metas(periodo,meta_ingresos) VALUES('2026-11',50000)")
        self.cierres_noviembre(40000)
        self.correr(F(2026, 12, 5))
        self.assertEqual([g for g in self.gastos() if g[3] == "Bono meta del mes"], [])

    def test_solo_el_primer_sabado(self):
        self.cierres_noviembre(99999)
        self.correr(F(2026, 12, 12))                          # segundo sábado
        self.assertEqual([g for g in self.gastos() if g[3] == "Bono meta del mes"], [])

    def test_espera_si_hay_cierres_sin_revisar_avisa_al_tercer_intento_y_paga_al_revisarse(self):
        self.cierres_noviembre(31000, revisado=0)
        self.correr(F(2026, 12, 5))
        self.correr(F(2026, 12, 6))
        self.assertEqual(self.avisos, [])
        self.assertEqual([g for g in self.gastos() if g[3] == "Bono meta del mes"], [])
        self.correr(F(2026, 12, 7))                           # tercer intento fallido
        self.assertEqual(len(self.avisos), 1)
        self.assertIn("Intentos: 3", self.avisos[0])
        self.assertIn("Bono meta del mes de Jeremy", self.avisos[0])
        self.correr(F(2026, 12, 8))
        self.assertEqual(len(self.avisos), 1)                 # un solo aviso, no uno por día
        self.con.execute("UPDATE ingresos SET revisado=1")
        r = self.correr(F(2026, 12, 9))
        self.assertEqual(r["generados"], ["bono:Jeremy:2026-11"])
        self.assertEqual(self.con.execute("SELECT estado, intentos FROM pagos_automaticos WHERE clave='bono:Jeremy:2026-11'").fetchone()[:], ("generado", 4))

    def test_varias_corridas_el_mismo_dia_cuentan_un_intento(self):
        self.cierres_noviembre(31000, revisado=0)
        for _ in range(5):
            self.correr(F(2026, 12, 5))
        self.assertEqual(self.avisos, [])
        self.assertEqual(self.con.execute("SELECT intentos FROM pagos_automaticos WHERE clave='bono:Jeremy:2026-11'").fetchone()[0], 1)

    def test_se_abandona_a_los_7_dias_y_avisa_si_no_se_habia_avisado(self):
        self.cierres_noviembre(31000, revisado=0)
        self.correr(F(2026, 12, 5))
        self.correr(F(2026, 12, 12))                          # siete días después ya no se reintenta
        self.assertEqual(self.con.execute("SELECT estado FROM pagos_automaticos WHERE clave='bono:Jeremy:2026-11'").fetchone()[0], "abandonado")
        self.assertTrue(any("dejó de intentar" in a for a in self.avisos))
        self.con.execute("UPDATE ingresos SET revisado=1")
        self.correr(F(2026, 12, 13))
        self.assertEqual([g for g in self.gastos() if g[3] == "Bono meta del mes"], [])


class Recurrentes(Base):
    def crear(self, **datos):
        base = {"tipo": "Servicios", "concepto": "Internet", "monto": 899, "forma_pago": "electronico", "periodicidad": "mensual"}
        base.update(datos)
        return D.guardar_recurrente(self.con, None, base, "Ricardo", hoy=self.hoy)

    hoy = F(2026, 12, 2)

    def setUp(self):
        super().setUp()
        self.con.execute("UPDATE usuarios SET nomina=NULL, dia_pago=NULL, bono=NULL")      # aquí solo interesan los recurrentes

    def test_mensual_en_su_fecha_con_la_forma_de_pago(self):
        self.crear(primera_fecha="2026-12-10")
        self.correr(F(2026, 12, 9))
        self.assertEqual(self.gastos("Servicios"), [])
        self.correr(F(2026, 12, 10))
        self.assertEqual(self.gastos("Servicios"), [("2026-12-10", "Sistema", "Servicios", "Internet", 0.0, 899.0, 0, "verde")])
        self.correr(F(2027, 1, 10))
        self.assertEqual(len(self.gastos("Servicios")), 2)

    def test_un_gasto_creado_hoy_no_genera_el_gasto_de_hoy(self):
        self.crear(periodicidad="diario", concepto="Garrafón")
        self.correr(self.hoy)
        self.assertEqual(self.gastos("Servicios"), [])
        self.correr(F(2026, 12, 3))
        self.assertEqual(len(self.gastos("Servicios")), 1)

    def test_semanal_quincenal_y_apagado(self):
        s = self.crear(periodicidad="semanal", dia_semana="martes", concepto="Agua", forma_pago="efectivo", monto=240)
        q = self.crear(periodicidad="quincenal", primera_fecha="2026-12-04", concepto="Limpieza")
        self.correr(F(2026, 12, 4))
        self.correr(F(2026, 12, 8))
        self.correr(F(2026, 12, 18))
        self.assertEqual([(g[0], g[3]) for g in self.gastos("Servicios") if g[3] == "Limpieza"], [("2026-12-04", "Limpieza"), ("2026-12-18", "Limpieza")])
        self.assertEqual(self.gastos("Servicios")[1][4:6], (240.0, 0.0))
        D.guardar_recurrente(self.con, s["id"], {"tipo": "Servicios", "concepto": "Agua", "monto": 240, "forma_pago": "efectivo", "activo": 0}, "Ricardo", hoy=self.hoy)
        antes = len(self.gastos())
        self.correr(F(2026, 12, 22))                          # martes con el gasto apagado
        self.assertEqual(len(self.gastos()), antes)

    def test_un_recurrente_que_falla_se_reintenta_y_avisa_al_tercero(self):
        self.crear(primera_fecha="2026-12-10")
        self.con.execute("CREATE TRIGGER impide BEFORE INSERT ON egresos BEGIN SELECT RAISE(ABORT, 'disco lleno'); END")
        for d in (10, 11, 12):
            self.correr(F(2026, 12, d))
        self.assertEqual(len(self.avisos), 1)
        self.assertIn("Internet", self.avisos[0])
        self.assertIn("disco lleno", self.avisos[0])
        self.con.execute("DROP TRIGGER impide")
        r = self.correr(F(2026, 12, 13))
        self.assertEqual(r["generados"], ["recurrente:1:2026-12-10"])
        self.assertEqual(self.gastos("Servicios")[0][0], "2026-12-10")        # el gasto lleva la fecha en que tocaba, no la del reintento


class Calendario(unittest.TestCase):
    def test_horas(self):
        self.assertEqual(pagos.segundos_hasta(6, datetime.datetime(2026, 12, 2, 5, 0)), 3600)
        self.assertEqual(pagos.segundos_hasta(6, datetime.datetime(2026, 12, 2, 6, 0)), 86400)
        self.assertEqual(pagos.segundos_hasta(6.5, datetime.datetime(2026, 12, 2, 6, 0)), 1800)

    def test_mes_anterior(self):
        self.assertEqual(pagos._mes_anterior(F(2027, 1, 2)), "2026-12")
        self.assertEqual(R.mas_meses(F(2026, 1, 31), 1), F(2026, 2, 28))


if __name__ == "__main__":
    unittest.main()
