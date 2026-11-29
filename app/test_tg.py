"""Pruebas del receptor de Telegram contra un Telegram simulado (servidor HTTP local)."""
import datetime
import json
import os
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from lector_tg import almacen as AL
from lector_tg import receptor as RE
from lector_tg import turnos as TU
from lector_tg.api import ErrorTelegram, TelegramAPI, _utf16

TOKEN = "123:ABC"
CIERRES, OPERACIONES, OTRO = -1001, -1002, -1999


class Simulador:
    """Un Telegram de mentira: cola de actualizaciones, archivos y mensajes enviados."""

    def __init__(self):
        self.updates, self.enviados, self.archivos, self.peticiones = [], [], {}, []
        self.contador, self.fallar_archivo, self.error_429 = 0, False, 0
        sim = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, obj, codigo=200):
                cuerpo = json.dumps(obj).encode()
                self.send_response(codigo); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(cuerpo))); self.end_headers(); self.wfile.write(cuerpo)

            def do_GET(self):                                   # descarga de archivos
                ruta = self.path.split(f"/file/bot{TOKEN}/")[-1]
                if sim.fallar_archivo or ruta not in sim.archivos:
                    return self._json({"ok": False}, 500)
                datos = sim.archivos[ruta]
                self.send_response(200); self.send_header("Content-Length", str(len(datos))); self.end_headers(); self.wfile.write(datos)

            def do_POST(self):
                datos = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                metodo = self.path.rsplit("/", 1)[-1]
                sim.peticiones.append((metodo, datos))
                if f"/bot{TOKEN}/" not in self.path:
                    return self._json({"ok": False, "error_code": 401, "description": "Unauthorized"}, 401)
                if metodo == "getMe":
                    return self._json({"ok": True, "result": {"id": 1, "is_bot": True, "username": "bot_de_prueba"}})
                if metodo == "getUpdates":
                    desde = datos.get("offset", 0)
                    return self._json({"ok": True, "result": [u for u in sim.updates if u["update_id"] >= desde]})
                if metodo == "getFile":
                    fid = datos["file_id"]
                    if fid not in sim.archivos_ids:
                        return self._json({"ok": False, "error_code": 400, "description": "file not found"}, 400)
                    return self._json({"ok": True, "result": {"file_id": fid, "file_path": sim.archivos_ids[fid], "file_size": len(sim.archivos[sim.archivos_ids[fid]])}})
                if metodo == "sendMessage":
                    if sim.error_429:
                        sim.error_429 -= 1
                        return self._json({"ok": False, "error_code": 429, "description": "Too Many Requests", "parameters": {"retry_after": 2}}, 429)
                    sim.contador += 1
                    sim.enviados.append(datos)
                    return self._json({"ok": True, "result": {"message_id": 9000 + sim.contador, "chat": {"id": datos["chat_id"]}}})
                return self._json({"ok": False, "error_code": 404, "description": "no existe"}, 404)

        self.archivos_ids = {}
        self.servidor = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.servidor.server_port}"
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self._uid = 0

    def cerrar(self):
        self.servidor.shutdown(); self.servidor.server_close()

    # ---- fabricación de actualizaciones
    def _nuevo_id(self):
        self._uid += 1
        return self._uid

    def foto(self, file_id, contenido=b"JPEGDATA"):
        ruta = f"photos/{file_id}.jpg"
        self.archivos[ruta] = contenido
        self.archivos_ids[file_id] = ruta
        return {"file_id": file_id, "width": 800, "height": 600, "file_size": len(contenido)}

    def mensaje(self, chat, mid, texto="", cuando=None, usuario=(50, "Jeremy", "jeremy_g"), fotos=None, album=None, responde=None,
                edicion=False, bot=False, tipo="supergroup"):
        cuando = cuando or datetime.datetime(2026, 11, 28, 22, 5, tzinfo=TU.zona("America/Mexico_City"))
        m = {"message_id": mid, "date": int(cuando.timestamp()), "chat": {"id": chat, "type": tipo, "title": f"Grupo {chat}"},
             "from": {"id": usuario[0], "is_bot": bot, "first_name": usuario[1], "username": usuario[2]}}
        if fotos:
            m["photo"] = fotos
            if texto:
                m["caption"] = texto
        elif texto:
            m["text"] = texto
        if album:
            m["media_group_id"] = album
        if responde:
            m["reply_to_message"] = {"message_id": responde}
        if edicion:
            m["edit_date"] = m["date"] + 60
        u = {"update_id": self._nuevo_id(), ("edited_message" if edicion else "message"): m}
        self.updates.append(u)
        return u


class Base(unittest.TestCase):
    def setUp(self):
        self.sim = Simulador()
        self.raiz = tempfile.mkdtemp()
        self.dir = os.path.join(self.raiz, "telegram")
        self.cadena = f"{CIERRES}=cierres:cierre,gasto,pago;{OPERACIONES}=operaciones:gasto"
        self.dormido = []
        self.rec = self.nuevo()

    def nuevo(self):
        return RE.Receptor(TelegramAPI(TOKEN, self.sim.url), AL.Almacen(self.dir), RE.leer_chats(self.cadena), TU.zona("America/Mexico_City"),
                           dormir=self.dormido.append, reloj=lambda: 1000.0 + sum(self.dormido))

    def tearDown(self):
        self.rec.al.con.close(); self.sim.cerrar(); shutil.rmtree(self.raiz, ignore_errors=True)

    def filas(self):
        return [dict(f) for f in self.rec.al.con.execute("SELECT * FROM mensajes ORDER BY chat_id, message_id")]


class Recepcion(Base):
    def test_guarda_texto_foto_y_datos_del_autor(self):
        self.sim.mensaje(CIERRES, 10, "Cierre vespertino", fotos=[self.sim.foto("chica", b"x"), self.sim.foto("grande_abcdefgh", b"GRANDE")])
        self.assertEqual(self.rec.ciclo(), 1)
        f = self.filas()[0]
        self.assertEqual((f["grupo"], f["texto"], f["usuario"], f["username"], f["adjunto"]), ("cierres", "Cierre vespertino", "Jeremy", "jeremy_g", "photo"))
        self.assertEqual(f["enviado_local"], "2026-11-28 22:05:00")
        self.assertEqual(f["enviado_utc"], "2026-11-29T04:05:00Z")
        with open(self.rec.al.ruta_foto(f["foto"]), "rb") as fh:
            self.assertEqual(fh.read(), b"GRANDE", "se guarda la foto de mayor tamaño")

    def test_descarta_chats_no_permitidos_y_solo_anota_su_identidad(self):
        self.sim.mensaje(OTRO, 1, "chisme del grupo familiar", fotos=[self.sim.foto("zzzzzzzz")])
        self.sim.mensaje(CIERRES, 2, "cierre")
        self.rec.ciclo()
        self.assertEqual([f["chat_id"] for f in self.filas()], [CIERRES])
        v = self.rec.al.con.execute("SELECT * FROM chats_vistos WHERE chat_id=?", (OTRO,)).fetchone()
        self.assertEqual(v["mensajes"], 1)
        self.assertNotIn("chisme", json.dumps([dict(r) for r in self.rec.al.con.execute("SELECT * FROM chats_vistos")]))
        self.assertFalse(os.listdir(os.path.join(self.dir, "fotos")) and os.path.exists(os.path.join(self.dir, "fotos", str(OTRO))))

    def test_ignora_mensajes_de_otros_bots(self):
        self.sim.mensaje(CIERRES, 1, "soy otro bot", bot=True)
        self.rec.ciclo()
        self.assertEqual(self.filas(), [])

    def test_album_y_respuesta(self):
        self.sim.mensaje(CIERRES, 21, "Cierre M", fotos=[self.sim.foto("a1aaaaaa")], album="G1")
        self.sim.mensaje(CIERRES, 22, fotos=[self.sim.foto("a2aaaaaa")], album="G1")
        self.sim.mensaje(CIERRES, 23, "sí, son $120 de tarjeta", responde=9001, usuario=(51, "Rodolfo", None))
        self.rec.ciclo()
        f = {x["message_id"]: x for x in self.filas()}
        self.assertEqual(f[21]["media_group_id"], f[22]["media_group_id"], "G1")
        self.assertEqual(f[23]["responde_a"], 9001)
        # el álbum se entrega completo y solo cuando lleva quieto un rato
        ahora = AL.ahora_utc()
        self.assertEqual(self.rec.al.sin_procesar(quietud_seg=10, ahora=ahora), [])
        grupos = self.rec.al.sin_procesar(quietud_seg=10, ahora=ahora + datetime.timedelta(seconds=30))
        self.assertEqual(sorted(len(g) for g in grupos), [1, 2])
        self.rec.al.marcar_procesados(grupos[0] + grupos[1])
        self.assertEqual(self.rec.al.sin_procesar(quietud_seg=0, ahora=ahora + datetime.timedelta(seconds=60)), [])

    def test_edicion_conserva_la_version_anterior_y_reabre_el_mensaje(self):
        self.sim.mensaje(CIERRES, 30, "total 1000")
        self.rec.ciclo()
        self.rec.al.marcar_procesados(self.filas())
        self.sim.mensaje(CIERRES, 30, "total 1200", edicion=True)
        self.rec.ciclo()
        f = self.filas()[0]
        self.assertEqual((f["texto"], f["editado"], f["procesado"]), ("total 1200", 1, 0))
        ant = self.rec.al.con.execute("SELECT texto_anterior FROM ediciones").fetchall()
        self.assertEqual([a[0] for a in ant], ["total 1000"])

    def test_edicion_que_cambia_la_foto_descarga_la_nueva(self):
        self.sim.mensaje(CIERRES, 31, "x", fotos=[self.sim.foto("vieja1234", b"VIEJA")])
        self.rec.ciclo()
        self.sim.mensaje(CIERRES, 31, "x", fotos=[self.sim.foto("nueva5678", b"NUEVA")], edicion=True)
        self.rec.ciclo()
        f = self.filas()[0]
        with open(self.rec.al.ruta_foto(f["foto"]), "rb") as fh:
            self.assertEqual(fh.read(), b"NUEVA")

    def test_reinicio_no_pierde_ni_duplica(self):
        self.sim.mensaje(CIERRES, 41, "uno")
        self.sim.mensaje(CIERRES, 42, "dos")
        self.rec.ciclo()
        self.sim.mensaje(CIERRES, 43, "tres (llegó con el receptor apagado)")
        self.rec = self.nuevo()                                     # reinicio: nueva conexión al mismo almacén
        self.rec.ciclo()
        self.assertEqual([f["message_id"] for f in self.filas()], [41, 42, 43])
        self.assertEqual(self.rec.ciclo(), 0)
        # si el programa se cayó ANTES de confirmar el lote, Telegram lo reenvía y no se duplica ni se vuelve a aplicar
        self.rec.al.con.execute("UPDATE estado SET valor='0' WHERE clave='ultimo_update'")
        self.rec.ciclo()
        self.assertEqual(len(self.filas()), 3)
        self.assertEqual(self.rec.al.con.execute("SELECT COUNT(*) FROM ediciones").fetchone()[0], 0)

    def test_foto_que_falla_se_reintenta_y_no_se_entrega_a_medias(self):
        self.sim.fallar_archivo = True
        self.sim.mensaje(CIERRES, 51, "cierre", fotos=[self.sim.foto("fallafal")])
        self.rec.ciclo()
        f = self.filas()[0]
        self.assertIsNone(f["foto"]); self.assertTrue(f["foto_error"])
        listos = self.rec.al.sin_procesar(quietud_seg=0, ahora=AL.ahora_utc() + datetime.timedelta(seconds=60))
        self.assertEqual(listos, [], "no se entrega un mensaje cuya foto aún no baja")
        self.sim.fallar_archivo = False
        self.rec.ciclo()
        self.assertIsNotNone(self.filas()[0]["foto"])

    def test_foto_de_mas_de_20_mb_se_marca_y_no_bloquea(self):
        self.sim.mensaje(CIERRES, 52, "enorme", fotos=[self.sim.foto("enorme12", b"0")])
        self.sim.archivos["photos/enorme12.jpg"] = b"0" * (20 * 1024 * 1024 + 1)
        self.rec.ciclo()
        f = self.filas()[0]
        self.assertTrue(f["foto_error"].startswith("grande"))
        self.assertEqual(len(self.rec.al.sin_procesar(quietud_seg=0, ahora=AL.ahora_utc() + datetime.timedelta(seconds=60))), 1)

    def test_documento_imagen_se_trata_como_foto_y_otros_adjuntos_se_anotan(self):
        u = self.sim.mensaje(CIERRES, 61, "como archivo")
        self.sim.foto("docimg12", b"DOC")
        u["message"]["document"] = {"file_id": "docimg12", "mime_type": "image/jpeg"}
        v = self.sim.mensaje(CIERRES, 62, "nota de voz")
        v["message"]["voice"] = {"file_id": "vozvoz12"}
        self.rec.ciclo()
        f = {x["message_id"]: x for x in self.filas()}
        self.assertEqual((f[61]["adjunto"], bool(f[61]["foto"])), ("document", True))
        self.assertEqual((f[62]["adjunto"], f[62]["foto"]), ("voice", None))

    def test_retencion_solo_borra_lo_procesado_y_viejo(self):
        self.sim.mensaje(CIERRES, 71, "viejo procesado", fotos=[self.sim.foto("retenc01")])
        self.sim.mensaje(CIERRES, 72, "viejo pendiente")
        self.rec.ciclo()
        self.rec.al.marcar_procesados([self.filas()[0]])
        ruta = self.rec.al.ruta_foto(self.filas()[0]["foto"])
        self.assertEqual(self.rec.al.purgar(30, ahora=AL.ahora_utc() + datetime.timedelta(days=60)), 1)
        self.assertEqual([f["message_id"] for f in self.filas()], [72])
        self.assertFalse(os.path.exists(ruta))


class Espacio(Base):
    def test_fotos_en_otro_disco_y_compatibilidad_con_rutas_guardadas(self):
        otro = tempfile.mkdtemp()
        try:
            self.rec.al.con.close()
            self.rec = RE.Receptor(TelegramAPI(TOKEN, self.sim.url), AL.Almacen(self.dir, fotos=otro), RE.leer_chats(self.cadena),
                                   TU.zona("America/Mexico_City"), dormir=self.dormido.append)
            self.sim.mensaje(CIERRES, 81, "cierre", fotos=[self.sim.foto("disco2ab", b"DATOS")])
            self.rec.ciclo()
            f = self.filas()[0]
            self.assertTrue(f["foto"].startswith("fotos/") or f["foto"].startswith("fotos" + os.sep), "la base conserva la ruta lógica")
            real = self.rec.al.ruta_foto(f["foto"])
            self.assertTrue(real.startswith(otro), real)
            with open(real, "rb") as fh:
                self.assertEqual(fh.read(), b"DATOS")
            self.assertFalse(os.listdir(os.path.join(self.dir, "fotos")), "nada se guardó en la carpeta por omisión")
        finally:
            shutil.rmtree(otro, ignore_errors=True)

    def test_tope_de_espacio_borra_primero_lo_procesado_y_mas_viejo_y_no_vuelve_a_bajarlo(self):
        for i, antiguedad in enumerate((3, 2, 1)):
            self.sim.mensaje(CIERRES, 90 + i, "x", fotos=[self.sim.foto(f"tope{i}abcd", b"A" * 1000)],
                             cuando=datetime.datetime(2026, 11, 28 - antiguedad, 22, 0, tzinfo=TU.zona("America/Mexico_City")))
        self.sim.mensaje(CIERRES, 99, "pendiente", fotos=[self.sim.foto("pendi1234", b"B" * 1000)])
        self.rec.ciclo()
        self.assertEqual(self.rec.al.tamano_fotos(), 4000)
        self.rec.al.marcar_procesados([m for m in self.filas() if m["message_id"] < 99])
        borradas, tam = self.rec.al.purgar_por_tamano(2500)
        self.assertEqual((borradas, tam), (2, 2000))
        f = {m["message_id"]: m for m in self.filas()}
        self.assertEqual((f[90]["foto"], f[90]["foto_error"], f[91]["foto"]), (None, "purgada", None))
        self.assertIsNotNone(f[92]["foto"]); self.assertIsNotNone(f[99]["foto"])
        self.rec.ciclo()
        self.assertEqual(self.rec.al.tamano_fotos(), 2000, "las purgadas no se vuelven a descargar")
        # lo pendiente nunca se borra, aunque se pase del tope
        self.rec.al.marcar_procesados([f[92]])
        self.assertEqual(self.rec.al.purgar_por_tamano(10), (1, 1000))
        self.assertIsNotNone({m["message_id"]: m for m in self.filas()}[99]["foto"])


class Politicas(Base):
    """Una foto procesada dura 1 día; lo que no se registra se conserva y se avisa en operaciones pasadas 24 h."""

    def ahora(self, horas=0):
        return AL.ahora_utc() + datetime.timedelta(hours=horas)

    def llegan(self, *mensajes):
        """mensajes = (id, texto, horas_de_antiguedad, foto_bytes|None)"""
        for mid, texto, horas, foto in mensajes:
            cuando = datetime.datetime.now(TU.zona("America/Mexico_City")) - datetime.timedelta(hours=horas)
            self.sim.mensaje(CIERRES, mid, texto, cuando=cuando, fotos=[self.sim.foto(f"p{mid:07d}", foto)] if foto else None)
        self.rec.ciclo()

    def foto_de(self, mid):
        return next(f for f in self.filas() if f["message_id"] == mid)["foto"]

    def test_por_omision_foto_procesada_dura_un_dia_y_el_texto_se_queda(self):
        self.assertEqual((self.rec.pol.fotos_dias, self.rec.pol.alerta_horas, self.rec.pol.mensajes_dias), (1.0, 24.0, 30.0))
        self.llegan((1, "viejo procesado", 30, b"A"), (2, "reciente procesado", 5, b"B"), (3, "viejo pendiente", 30, b"C"))
        self.rec.al.latido_lectura()                                 # la lectura está viva
        self.rec.al.marcar_procesados([m for m in self.filas() if m["message_id"] in (1, 2)])
        self.rec.mantenimiento()
        f = {m["message_id"]: m for m in self.filas()}
        self.assertEqual((f[1]["foto"], f[1]["foto_error"]), (None, "purgada"))
        self.assertEqual(f[1]["texto"], "viejo procesado", "el mensaje se queda aunque la foto se borre")
        self.assertIsNotNone(f[2]["foto"], "la de menos de un día se conserva")
        self.assertIsNotNone(f[3]["foto"], "la pendiente se conserva hasta que se registre")

    def test_sin_lectura_activa_nada_espera_y_se_aplica_la_edad_a_todo(self):
        self.llegan((1, "viejo", 30, b"A"), (2, "reciente", 2, b"B"))
        self.rec.mantenimiento()                                     # nadie ha dicho que la lectura esté viva
        f = {m["message_id"]: m for m in self.filas()}
        self.assertIsNone(f[1]["foto"]); self.assertIsNotNone(f[2]["foto"])
        self.assertEqual(self.sim.enviados, [], "sin lectura no se avisa de pendientes (todo estaría pendiente)")

    def test_aviso_en_operaciones_con_el_detalle_una_sola_vez_y_repite_cada_dia(self):
        self.llegan((1, "cierre V muy borroso, total ilegible", 30, b"A"), (2, "reciente", 2, b"B"))
        self.rec.al.latido_lectura()
        self.rec.al.marcar_error(CIERRES, 1, "La API respondió 503 al guardar el cierre")
        self.assertEqual(self.rec.avisar_pendientes(), 1)
        e = self.sim.enviados
        self.assertEqual((len(e), e[0]["chat_id"]), (1, OPERACIONES), "un solo mensaje, en el grupo de operaciones")
        texto = e[0]["text"]
        for esperado in ("más de 24 h", "cierres", "Jeremy", "foto #1", "cierre V muy borroso", "La API respondió 503", "se conservan hasta que se registren"):
            self.assertIn(esperado, texto)
        self.assertNotIn("#2", texto, "el de hace 2 horas todavía no cuenta")
        self.assertEqual(self.rec.avisar_pendientes(), 0, "no se repite en la siguiente revisión")
        self.assertEqual(len(self.sim.enviados), 1)
        self.assertEqual(self.rec.avisar_pendientes(self.ahora(25)), 2, "a las 24 h vuelve a avisar mientras siga pendiente (ya venció también el #2)")
        self.assertEqual(len(self.sim.enviados), 2)
        self.rec.al.marcar_procesados(self.filas())
        self.assertEqual(self.rec.avisar_pendientes(self.ahora(60)), 0, "registrado = se acabó el aviso")

    def test_un_mensaje_nuevo_vencido_dispara_aviso_aunque_el_ultimo_sea_reciente(self):
        self.llegan((1, "uno", 30, b"A"))
        self.rec.al.latido_lectura()
        self.rec.avisar_pendientes()
        self.llegan((2, "dos", 26, b"B"))
        self.assertEqual(self.rec.avisar_pendientes(), 2)
        self.assertIn("2 mensaje(s)", self.sim.enviados[-1]["text"])

    def test_aviso_largo_se_resume_y_sin_chat_de_operaciones_no_truena(self):
        self.llegan(*[(i, f"msg {i}", 30, None) for i in range(1, 15)])
        self.rec.al.latido_lectura()
        self.rec.avisar_pendientes()
        t = self.sim.enviados[0]["text"]
        self.assertIn("14 mensaje(s)", t); self.assertIn("… y 4 más.", t); self.assertLess(len(t), 4096)
        self.rec.chats = {CIERRES: self.rec.chats[CIERRES]}            # sin chat «operaciones» configurado
        self.rec.al.guardar_estado("ultimo_aviso_pendientes", "2000-01-01T00:00:00Z")
        self.assertEqual(self.rec.avisar_pendientes(), 0)

    def test_lectura_viva_caduca_si_no_da_latidos(self):
        self.assertFalse(self.rec.al.lectura_activa())
        self.rec.al.latido_lectura()
        self.assertTrue(self.rec.al.lectura_activa())
        self.assertFalse(self.rec.al.lectura_activa(self.ahora(1)), "sin latidos por más de 10 minutos = lectura caída")

    def test_sin_red_al_arrancar_no_se_cae_y_reintenta(self):
        import urllib.error, socket
        llamadas = []
        def quien_soy():
            llamadas.append(1)
            if len(llamadas) < 3:
                raise urllib.error.URLError(socket.gaierror(-3, "Temporary failure in name resolution"))
            return {"username": "bot"}
        self.rec.api.quien_soy = quien_soy
        esperas = []
        self.rec.dormir = esperas.append
        self.assertEqual(self.rec.conectar()["username"], "bot")
        self.assertEqual((len(llamadas), esperas), (3, [1, 2]))

    def test_variables_de_entorno(self):
        p = RE.desde_entorno({"TG_TOKEN": "1:A", "DB_DIR": tempfile.mkdtemp(), "TG_CHATS": self.cadena}).pol
        self.assertEqual((p.fotos_dias, p.mensajes_dias, p.tope_fotos_mb, p.alerta_horas, p.alias_alertas), (1.0, 30.0, 1024, 24.0, "operaciones"))
        p = RE.desde_entorno({"TG_TOKEN": "1:A", "DB_DIR": tempfile.mkdtemp(), "TG_CONSERVAR_DIAS": "2", "TG_ALERTA_HORAS": "12"}).pol
        self.assertEqual((p.fotos_dias, p.alerta_horas), (2.0, 12.0))


class Envio(Base):
    def test_mencion_con_acentos_usa_desplazamientos_utf16(self):
        self.rec.enviar(CIERRES, "¿el total de la libreta es $1,450?", responder_a=10, mencionar=(50, "José 😀 Ñandú"))
        e = self.sim.enviados[0]
        self.assertEqual(e["text"], "José 😀 Ñandú, ¿el total de la libreta es $1,450?")
        self.assertEqual(e["entities"][0]["length"], _utf16("José 😀 Ñandú"))
        self.assertEqual(e["entities"][0]["length"], 13, "el emoji cuenta como 2 unidades UTF-16")
        self.assertEqual(e["reply_parameters"]["message_id"], 10)
        self.assertEqual(self.rec.al.con.execute("SELECT responde_a FROM enviados").fetchone()[0], 10)

    def test_no_escribe_en_chats_no_permitidos(self):
        with self.assertRaises(ValueError):
            self.rec.enviar(OTRO, "hola")
        self.assertEqual(self.sim.enviados, [])

    def test_respeta_el_espacio_entre_mensajes_y_el_429(self):
        self.rec.enviar(CIERRES, "uno")
        self.rec.enviar(CIERRES, "dos")
        self.assertAlmostEqual(self.dormido[0], 3.1, places=1)
        self.sim.error_429 = 1
        self.rec.enviar(OPERACIONES, "error del sistema")
        self.assertIn(3.0, self.dormido, "espera lo que pide Telegram (2 s + 1)")
        self.assertEqual(len(self.sim.enviados), 3)


class Servicio(Base):
    def test_token_incorrecto_y_conflicto_no_tumban_el_servicio(self):
        mal = RE.Receptor(TelegramAPI("999:MAL", self.sim.url), self.rec.al, self.rec.chats, self.rec.zona, dormir=self.dormido.append)
        with self.assertRaises(ErrorTelegram) as c:
            mal.api.actualizaciones(1, 0)
        self.assertEqual(c.exception.codigo, 401)

    def test_salud_y_configuracion(self):
        entorno = {"DB_DIR": self.raiz}
        self.assertFalse(RE.salud(entorno), "sin latido todavía")
        self.rec.latido()
        self.assertTrue(RE.salud(entorno))
        os.utime(os.path.join(self.dir, "vivo"), (1, 1))
        self.assertFalse(RE.salud(entorno), "latido viejo = el servicio se colgó")
        with self.assertRaises(ValueError):
            RE.leer_chats("esto-no-es-valido")
        with self.assertRaises(SystemExit):
            RE.desde_entorno({})

    def test_bucle_se_recupera_de_conflicto_409_y_de_cortes_de_red(self):
        import io
        import contextlib
        import urllib.error
        rec = self.rec
        guion = [ErrorTelegram(409, "Conflict: terminated by other getUpdates request"), urllib.error.URLError("sin red"), [], []]

        class Falso:
            def quien_soy(self_):
                return {"username": "falso"}

            def actualizaciones(self_, desde, espera):
                x = guion.pop(0)
                if isinstance(x, Exception):
                    raise x
                return x
        rec.api = Falso()
        vueltas = []
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            rec.correr(parar=lambda: (vueltas.append(1), len(vueltas) > 4)[1])
        texto = salida.getvalue()
        self.assertIn("conflicto 409", texto)
        self.assertIn("sin conexión", texto)
        self.assertEqual(guion, [], "siguió leyendo después de los errores")
        self.assertTrue(RE.salud({"DB_DIR": self.raiz}))
        self.assertEqual(self.dormido[:2], [1, 2], "espera creciente entre reintentos")


class Turnos(unittest.TestCase):
    Z = TU.zona("America/Mexico_City")

    def hora(self, h, m, s=0):
        return datetime.datetime(2026, 11, 28, h, m, s, tzinfo=self.Z)

    def test_turno_de_un_reporte_de_cierre(self):
        for h, m, esperado in [(21, 29, "M"), (21, 30, "V"), (22, 0, "V"), (23, 30, "V"), (23, 31, "M"), (0, 10, "M"), (9, 0, "M"), (14, 59, "M"), (15, 5, "M")]:
            self.assertEqual(TU.turno_de_llegada(self.hora(h, m)), esperado, f"{h}:{m:02d}")

    def test_turno_en_servicio_de_un_aviso_de_pago(self):
        for h, m, esperado in [(6, 0, "M"), (14, 59, "M"), (15, 0, "V"), (22, 59, "V")]:
            self.assertEqual(TU.turno_en_servicio(self.hora(h, m))[0], esperado)
        self.assertEqual(TU.turno_en_servicio(self.hora(5, 59)), (None, datetime.date(2026, 11, 27)))
        self.assertEqual(TU.turno_en_servicio(self.hora(23, 0)), (None, datetime.date(2026, 11, 28)))


if __name__ == "__main__":
    unittest.main()
