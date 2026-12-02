"""Pruebas del receptor de Telegram contra un Telegram simulado (servidor HTTP local)."""
import datetime
import json
import os
os.environ.setdefault("LOGS_ARCHIVO", "false")   # las pruebas no escriben en <datos>/logs (la de logs lo enciende con una carpeta temporal)
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from lector_tg import almacen as AL
from lector_tg import fechas as FE
from lector_tg import grupos as GR
from lector_tg import importar_whatsapp as WA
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
                if metodo in ("answerCallbackQuery", "editMessageText"):
                    return self._json({"ok": True, "result": True})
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

    def voz(self, chat, mid, file_id="voz1", usuario=(50, "Jeremy", "jeremy_g"), contenido=b"OGGDATA"):
        ruta = f"voice/{file_id}.oga"
        self.archivos[ruta] = contenido
        self.archivos_ids[file_id] = ruta
        u = self.mensaje(chat, mid, usuario=usuario)
        u["message"]["voice"] = {"file_id": file_id, "duration": 4}
        return u

    def boton(self, chat, mid_bot, dato, usuario=(50, "Jeremy", "jeremy_g"), texto="¿qué fue?", etiquetas=None):
        """Alguien pulsa un botón de un mensaje del bot."""
        teclado = [[{"text": e, "callback_data": f"g1:concepto:{i}"} for i, e in enumerate(etiquetas or ["2 x agua", "Otro"])]]
        u = {"update_id": self._nuevo_id(), "callback_query": {"id": f"cb{self._uid}", "from": {"id": usuario[0], "first_name": usuario[1]}, "data": dato,
             "message": {"message_id": mid_bot, "chat": {"id": chat, "type": "supergroup"}, "text": texto, "reply_markup": {"inline_keyboard": teclado}}}}
        self.updates.append(u)
        return u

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


class Voz(Base):
    def test_una_nota_de_voz_se_descarga_como_ogg(self):
        self.sim.voz(CIERRES, 70, "vozvoz70")
        self.rec.ciclo(espera_larga=0)
        (f,) = self.filas()
        self.assertEqual((f["adjunto"], f["file_id"]), ("voice", "vozvoz70"))
        self.assertTrue(f["foto"].endswith(".ogg"))
        with open(self.rec.al.ruta_foto(f["foto"]), "rb") as a:
            self.assertEqual(a.read(), b"OGGDATA")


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

    def test_ver_distingue_foto_purgada_de_foto_sin_descargar(self):
        import subprocess
        self.llegan((1, "viejo", 30, b"A"), (2, "reciente", 1, b"B"))
        self.rec.mantenimiento()                                     # la de 30 h se purga
        self.rec.al.con.execute("UPDATE mensajes SET foto=NULL, foto_error=NULL WHERE message_id=2")   # una que nunca se bajó
        self.rec.al.con.commit()
        r = subprocess.run([sys.executable, "-m", "lector_tg", "--ver", "5"], capture_output=True, text=True,
                           env={**os.environ, "DB_DIR": self.raiz}, cwd=os.path.dirname(os.path.abspath(__file__)))
        self.assertIn("[photo purgada]", r.stdout)
        self.assertIn("[photo SIN DESCARGAR]", r.stdout)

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


def _m(mid, texto, minuto, segundo=0, usuario="Ric", username=None, uid=1, hora=2, dia=29):
    """Un mensaje de prueba enviado a las `hora`:`minuto`:`segundo` UTC (en México son 6 horas menos)."""
    return {"chat_id": CIERRES, "message_id": mid, "texto": texto, "usuario": usuario, "username": username, "usuario_id": uid,
            "enviado_utc": f"2026-11-{dia:02d}T{hora:02d}:{minuto:02d}:{segundo:02d}Z"}


class Reportes(unittest.TestCase):
    """Regla de los 2 minutos, marcas J/R y turno por persona."""

    def ids(self, grupos):
        return [[m["message_id"] for m in g["mensajes"]] for g in grupos]

    def test_reportes_por_ventana_de_dos_minutos(self):
        gs = GR.agrupar([_m(1, "J cierre", 0), _m(2, "", 1, 50), _m(3, "", 3, 40),        # 1:50 y 1:50 entre sí: mismo reporte
                         _m(4, "", 6, 0),                                                 # 2:20 desde el anterior: otro reporte
                         _m(5, "R cierre", 9, 0)], ventana_seg=120)
        self.assertEqual(self.ids(gs), [[1, 2, 3], [4], [5]])
        self.assertEqual([g["dueno"] for g in gs], ["J", None, "R"])

    def test_por_omision_la_ventana_es_de_un_minuto(self):
        self.assertEqual(GR.VENTANA_SEG, 60)
        gs = GR.agrupar([_m(1, "", 0), _m(2, "", 1, 0), _m(3, "", 2, 1)])
        self.assertEqual(self.ids(gs), [[1, 2], [3]], "exactamente 1 minuto todavía cuenta; 1:01 ya no")
        # el caso del 12/11 (una tanda 4 minutos después) hoy se parte en dos reportes; con TG_VENTANA_MIN=5 vuelve a ser uno
        m = [_m(1, "", 57, hora=3), _m(2, "", 57, 1, hora=3), _m(3, "", 57, 2, hora=3), _m(4, "", 1, 0, hora=4)]
        self.assertEqual(self.ids(GR.agrupar(m)), [[1, 2, 3], [4]])
        self.assertEqual(self.ids(GR.agrupar(m, 300)), [[1, 2, 3, 4]])

    def test_la_ventana_se_cambia_con_tg_ventana_min(self):
        e = {"TZ": "America/Mexico_City"}
        self.assertEqual(RE.reglas_desde_entorno(e).ventana_seg, 60)
        self.assertEqual(RE.reglas_desde_entorno({**e, "TG_VENTANA_MIN": "2"}).ventana_seg, 120)
        self.assertEqual(RE.reglas_desde_entorno({**e, "TG_VENTANA_MIN": ""}).ventana_seg, 60)

    def test_exactamente_dos_minutos_todavia_es_el_mismo_reporte(self):
        gs = GR.agrupar([_m(1, "J", 0), _m(2, "", 2, 0), _m(3, "", 4, 1)], ventana_seg=120)
        self.assertEqual(self.ids(gs), [[1, 2], [3]])

    def test_una_marca_de_otra_persona_abre_reporte_aunque_sea_inmediata_y_la_misma_no(self):
        gs = GR.agrupar([_m(1, "J cierre M", 0), _m(2, "J otra foto", 0, 20), _m(3, "R cierre V", 0, 40)])
        self.assertEqual(self.ids(gs), [[1, 2], [3]])
        self.assertEqual([g["dueno"] for g in gs], ["J", "R"])

    def test_la_marca_puede_llegar_despues_de_las_fotos_si_esta_en_el_plazo(self):
        gs = GR.agrupar([_m(1, "", 0), _m(2, "", 0, 10), _m(3, "r", 1, 0)])
        self.assertEqual((self.ids(gs), gs[0]["dueno"]), ([[1, 2, 3]], "R"))

    def test_que_cuenta_como_marca(self):
        for texto, esperado in (("J ", "J"), ("j hola", "J"), ("R", "R"), ("  r 585 de caja", "R"), ("Jeremy mandó", None), ("Ya pagaron", None),
                                ("Rodolfo", None), ("R,", None), ("", None), (None, None)):
            self.assertEqual(GR.marca(texto), esperado, repr(texto))

    def test_el_orden_de_llegada_no_importa_y_las_ediciones_no_cambian_el_reporte(self):
        gs = GR.agrupar([_m(3, "", 1, 0), _m(1, "J cierre", 0), _m(2, "", 0, 30)])
        self.assertEqual(self.ids(gs), [[1, 2, 3]])

    def test_turno_en_qa_por_marca_y_si_no_por_persona_y_si_no_por_hora(self):
        zona = TU.zona("America/Mexico_City")
        personal = GR.leer_personal("Jeremy=M; Rodolfo=V")
        qa = GR.Reglas(zona, qa=True, personal=personal)
        j, r = GR.agrupar([_m(1, "J cierre", 0)])[0], GR.agrupar([_m(1, "R cierre", 0)])[0]
        self.assertEqual((qa.turno(j), qa.turno(r)), (("M", "prefijo"), ("V", "prefijo")))
        sin = GR.agrupar([_m(1, "", 0, usuario="Rodolfo Pérez")])[0]
        self.assertEqual(qa.turno(sin), ("V", "persona"))
        anonimo = lambda minuto: GR.agrupar([_m(1, "", minuto, hora=3)])[0]
        self.assertEqual([qa.turno(anonimo(m)) for m in (10, 39, 40, 45, 50, 51)],
                         [("M", "hora"), ("M", "hora"), ("V", "hora"), ("V", "hora"), ("V", "hora"), ("M", "hora")], "minutos 40 a 50 = V")

    def test_turno_en_produccion_por_persona_ignora_las_marcas_y_si_no_por_hora(self):
        prod = GR.Reglas(TU.zona("America/Mexico_City"), qa=False, personal=GR.leer_personal("Jeremy=M;Rodolfo=V"))
        g = GR.agrupar([_m(1, "R cierre", 0, usuario="Jeremy Gómez")])[0]
        self.assertEqual(prod.turno(g), ("M", "persona"), "en producción manda quién lo envía, no la marca")
        por_username = GR.agrupar([_m(1, "", 0, usuario="Rod", username="Rodolfo")])[0]
        self.assertEqual(prod.turno(por_username), ("V", "persona"))
        # 22:00 en México = 04:00 UTC del día siguiente; 10:00 en México = 16:00 UTC
        noche = GR.agrupar([_m(1, "", 0, hora=4, dia=30, usuario="Dan")])[0]
        manana = GR.agrupar([_m(1, "", 0, hora=16, usuario="Dan")])[0]
        self.assertEqual((prod.turno(noche), prod.turno(manana)), (("V", "hora"), ("M", "hora")))

    def test_lista_de_personal_mal_escrita_avisa(self):
        for malo in ("Jeremy", "Jeremy=X", "=M"):
            with self.assertRaises(ValueError):
                GR.leer_personal(malo)
        self.assertEqual(GR.leer_personal(""), {})


def _pan(foto, fecha, *montos):
    return {"foto": foto, "fecha": fecha, "montos": list(montos)}


class FechasDeCierres(unittest.TestCase):
    """Fecha por pantalla > libreta > día de llegada; un cierre por fecha y turno."""
    LLEGADA = datetime.datetime(2026, 11, 6, 13, 42)

    def cierres(self, pantallas, libretas, llegada=None, turno="M", existentes=()):
        return FE.marcar_repetidos(FE.cierres_del_reporte(pantallas, libretas, llegada or self.LLEGADA, turno), existentes)

    def test_la_fecha_de_la_pantalla_manda_y_despues_la_de_la_libreta_y_al_final_la_de_llegada(self):
        c = self.cierres([_pan("p1", "2026-11-04", 1645)], [_pan("l1", "2026-11-03", 1645)])[0]
        self.assertEqual((str(c["fecha"]), c["origen_fecha"], c["estado"]), ("2026-11-04", "pantalla", "amarillo"))
        self.assertIn("no coinciden", c["observaciones"])
        c = self.cierres([_pan("p1", None, 172)], [_pan("l1", "2026-11-05", 172)])[0]
        self.assertEqual((str(c["fecha"]), c["origen_fecha"], c["estado"]), ("2026-11-05", "libreta", "verde"))
        c = self.cierres([_pan("p1", "2026-11-02", 400)], [_pan("l1", None, 400)])[0]
        self.assertEqual((str(c["fecha"]), c["origen_fecha"], c["estado"]), ("2026-11-02", "pantalla", "verde"))
        c = self.cierres([_pan("p1", None, 172)], [_pan("l1", None, 172)])[0]
        self.assertEqual((str(c["fecha"]), c["origen_fecha"], c["estado"]), ("2026-11-06", "recepcion", "amarillo"))
        self.assertIn("se tomó el día en que llegó el mensaje", c["observaciones"])

    def test_lote_de_tres_dias_cada_pantalla_con_su_libreta_por_el_monto(self):
        # Jeremy manda 3 cierres juntos y las fotos llegan revueltas
        pantallas = [_pan("p1", "2026-11-04", 1645, 1645), _pan("p2", "2026-11-05", 70, 70), _pan("p3", "2026-11-06", 172, 172)]
        libretas = [_pan("l3", None, 172, 172), _pan("l1", None, 1645, 1645), _pan("l2", "2026-11-05", 70, 70)]
        cs = {c["pantalla"]: c for c in self.cierres(pantallas, libretas)}
        self.assertEqual({k: (v["libreta"], str(v["fecha"])) for k, v in cs.items()},
                         {"p1": ("l1", "2026-11-04"), "p2": ("l2", "2026-11-05"), "p3": ("l3", "2026-11-06")})
        self.assertTrue(all(v["estado"] == "verde" for v in cs.values()))

    def test_los_montos_pueden_diferir_un_poco_pero_se_toma_el_mas_cercano(self):
        # sistema 766 (morralla 716) y libreta 716: el cierre del 03/11 de Rodolfo; el otro par es de otro día
        pantallas = [_pan("p1", "2026-11-03", 766, 716), _pan("p2", "2026-11-04", 905, 935)]
        libretas = [_pan("l2", None, 935, 935), _pan("l1", None, 716, 766)]
        cs = {c["pantalla"]: c["libreta"] for c in self.cierres(pantallas, libretas, turno="V")}
        self.assertEqual(cs, {"p1": "l1", "p2": "l2"})

    def test_emparejamiento_dudoso_y_fotos_sin_pareja_se_marcan(self):
        c = self.cierres([_pan("p1", "2026-11-04", 500), _pan("p2", "2026-11-05", 505)], [_pan("l1", None, 502), _pan("l2", None, 504)])
        self.assertTrue(any("no es claro" in x["observaciones"] for x in c))
        sola = self.cierres([_pan("p1", "2026-11-04", 500)], [])[0]
        self.assertEqual((sola["libreta"], sola["estado"]), (None, "amarillo"))
        self.assertIn("Falta la foto de la libreta", sola["observaciones"])
        lejos = self.cierres([_pan("p1", "2026-11-04", 100), _pan("p2", "2026-11-05", 3000)], [_pan("l1", None, 99999)])
        self.assertEqual(sum(1 for x in lejos if x["pantalla"] and x["libreta"]), 0, "montos que no se parecen no se emparejan")

    def test_un_cierre_por_fecha_y_turno_el_repetido_se_registra_en_rojo(self):
        cs = self.cierres([_pan("p1", "2026-11-04", 800), _pan("p2", "2026-11-04", 90)], [_pan("l1", None, 800), _pan("l2", None, 90)])
        self.assertEqual([c["estado"] for c in cs], ["verde", "rojo"])
        self.assertIn("cierre repetido", cs[1]["observaciones"])
        ya = self.cierres([_pan("p1", "2026-11-04", 800)], [_pan("l1", None, 800)], existentes=[("2026-11-04", "M")])[0]
        self.assertEqual(ya["estado"], "rojo")
        otro_turno = self.cierres([_pan("p1", "2026-11-04", 800)], [_pan("l1", None, 800)], existentes=[("2026-11-04", "V")])[0]
        self.assertEqual(otro_turno["estado"], "verde")

    def con_total(self, cierres, *totales):
        for c, t in zip(cierres, totales):
            c["total"] = t
        return cierres

    def test_mismo_monto_se_rechaza_y_monto_distinto_va_en_rojo(self):
        base = FE.cierres_del_reporte([_pan("p1", "2026-11-04", 800)], [_pan("l1", None, 800)], self.LLEGADA, "M")
        for total, esperado in ((800, "rechazado"), (805, "rechazado"), (795, "rechazado"), (806, "rojo"), (794, "rojo"), (None, "rojo")):
            c = self.con_total([dict(base[0])], total)
            FE.marcar_repetidos(c, existentes=[("2026-11-04", "M", 800)])
            self.assertEqual(c[0]["estado"], esperado, total)
        c = self.con_total([dict(base[0])], 806)
        FE.marcar_repetidos(c, existentes=[("2026-11-04", "M", 800)])
        self.assertIn("monto distinto", c[0]["observaciones"])
        c = self.con_total([dict(base[0])], 800)
        FE.marcar_repetidos(c, existentes=[("2026-11-04", "M")])
        self.assertEqual(c[0]["estado"], "rojo", "si no se conoce el monto de lo que ya hay, no se rechaza: se registra en rojo")

    def test_dentro_del_mismo_reporte_el_rechazado_no_ocupa_la_llave(self):
        lote = FE.cierres_del_reporte([_pan("a", "2026-11-04", 800), _pan("b", "2026-11-04", 800), _pan("c", "2026-11-04", 90)],
                                      [_pan("la", None, 800), _pan("lb", None, 800), _pan("lc", None, 90)], self.LLEGADA, "M")
        self.con_total(lote, 800, 802, 90)
        FE.marcar_repetidos(lote)
        estados = {c["pantalla"]: c["estado"] for c in lote}
        self.assertEqual((estados["b"], estados["c"]), ("rechazado", "rojo"))
        self.assertNotIn(estados["a"], ("rechazado", "rojo"), "el primero se queda con la llave (amarillo solo por el emparejamiento dudoso de montos iguales)")

    def test_fecha_de_llegada_repetida_dice_que_no_se_conoce_la_fecha_real_y_pierde_contra_la_vista_en_fotos(self):
        sin_fecha, con_fecha = self.cierres([_pan("a", None, 100)], [_pan("la", None, 100)])[0], None
        lote = FE.cierres_del_reporte([_pan("a", None, 100)], [_pan("la", None, 100)], self.LLEGADA, "M") + \
            FE.cierres_del_reporte([_pan("b", "2026-11-06", 700)], [_pan("lb", None, 700)], self.LLEGADA, "M")
        lote = FE.marcar_repetidos(lote)
        por_foto = {c["pantalla"]: c for c in lote}
        self.assertEqual((por_foto["b"]["estado"], por_foto["a"]["estado"]), ("verde", "rojo"), "la de fecha vista en fotos se queda con la llave")
        self.assertIn("no se conoce la fecha real", por_foto["a"]["observaciones"])
        self.assertIn("2026-11-06", por_foto["a"]["observaciones"])

    def test_batch_sin_fechas_el_primero_se_queda_y_los_demas_van_en_rojo(self):
        cs = self.cierres([_pan("p1", None, 100), _pan("p2", None, 200), _pan("p3", None, 300)],
                          [_pan("l1", None, 100), _pan("l2", None, 200), _pan("l3", None, 300)])
        self.assertEqual(sorted(c["estado"] for c in cs), ["amarillo", "rojo", "rojo"])

    def test_el_v_que_llega_despues_de_medianoche_es_del_dia_anterior(self):
        c = self.cierres([_pan("p", None, 50)], [_pan("l", None, 50)], llegada=datetime.datetime(2026, 11, 7, 0, 20), turno="V")[0]
        self.assertEqual(str(c["fecha"]), "2026-11-06")
        c = self.cierres([_pan("p", None, 50)], [_pan("l", None, 50)], llegada=datetime.datetime(2026, 11, 7, 0, 20), turno="M")[0]
        self.assertEqual(str(c["fecha"]), "2026-11-07")


class ImportarWhatsApp(unittest.TestCase):
    CHAT = ("2/11/2026, 10:55\u202fp.\u00a0m. - Rodolfo Coach: \u200eIMG-20261102-WA0000.jpg (archivo adjunto)\n"
            "2/11/2026, 10:55\u202fp.\u00a0m. - Rodolfo Coach: \u200eIMG-20261102-WA0001.jpg (archivo adjunto)\n"
            "Les comparto el cierre\n"
            "2/11/2026, 10:55 p. m. - Rodolfo Coach: \u200eIMG-20261102-WA0002.jpg (archivo adjunto)\n"
            "3/11/2026, 7:16 a. m. - Jeremy Ruiz: Buenos días\n"
            "primera línea\n"
            "y segunda línea\n"
            "3/11/2026, 12:05 p. m. - Richi Esgo: Ok\n"
            "3/11/2026, 12:06 a. m. - Richi Esgo: \u200eAUD-1.opus (archivo adjunto)\n")

    def setUp(self):
        self.raiz = tempfile.mkdtemp()
        self.fotos = os.path.join(self.raiz, "fotos_origen"); os.makedirs(self.fotos)
        for n in ("IMG-20261102-WA0000.jpg", "IMG-20261102-WA0001.jpg"):             # la WA0002 no viene en la exportación
            open(os.path.join(self.fotos, n), "wb").write(b"JPG-" + n.encode())
        self.chat = os.path.join(self.raiz, "chat.txt")
        open(self.chat, "w", encoding="utf-8").write(self.CHAT)
        self.destino = os.path.join(self.raiz, "destino")

    def tearDown(self):
        shutil.rmtree(self.raiz, ignore_errors=True)

    def importar(self):
        r = WA.importar(self.chat, self.fotos, self.destino)
        al = AL.Almacen(os.path.join(self.destino, "telegram"))
        self.addCleanup(al.con.close)
        return r, {m["message_id"]: dict(m) for m in al.con.execute("SELECT * FROM mensajes")}, al

    def test_lee_horas_en_espanol_pies_de_foto_y_mensajes_de_varias_lineas(self):
        r, m, al = self.importar()
        self.assertEqual((r["mensajes"], r["fotos"]), (6, 4))
        self.assertEqual(m[2]["texto"], "Les comparto el cierre", "el pie de la foto va en el mismo mensaje")
        self.assertEqual(m[4]["texto"], "Buenos días\nprimera línea\ny segunda línea")
        self.assertEqual((m[1]["enviado_local"], m[1]["enviado_utc"]), ("2026-11-02 22:55:00", "2026-11-03T04:55:00Z"), "10:55 p. m. de México")
        self.assertEqual(m[5]["enviado_local"][11:16], "12:05", "12:05 p. m. es mediodía")
        self.assertEqual(m[6]["enviado_local"][11:16], "00:06", "12:06 a. m. es pasada la medianoche")
        self.assertEqual(m[6]["adjunto"], "voice")

    def test_misma_estructura_que_telegram_fotos_albumes_y_orden_en_el_minuto(self):
        r, m, al = self.importar()
        self.assertEqual([m[i]["enviado_local"][-2:] for i in (1, 2, 3)], ["00", "01", "02"], "el orden del archivo dentro del minuto")
        self.assertEqual(m[1]["media_group_id"], m[2]["media_group_id"])
        self.assertIsNotNone(m[1]["media_group_id"]); self.assertIsNone(m[4]["media_group_id"])
        with open(al.ruta_foto(m[1]["foto"]), "rb") as f:
            self.assertEqual(f.read(), b"JPG-IMG-20261102-WA0000.jpg")
        self.assertEqual((m[3]["foto"], r["fotos_faltantes"]), (None, ["IMG-20261102-WA0002.jpg"]))
        self.assertIn("no trae el archivo", m[3]["foto_error"])
        self.assertEqual(m[1]["usuario"], "Rodolfo Coach"); self.assertEqual(m[1]["usuario_id"], m[2]["usuario_id"])
        self.assertNotEqual(m[1]["usuario_id"], m[4]["usuario_id"])

    def test_el_modulo_siguiente_lo_ve_igual_que_un_mensaje_de_telegram(self):
        r, m, al = self.importar()
        pendientes = al.sin_procesar(quietud_seg=0, ahora=AL.ahora_utc() + datetime.timedelta(days=1))
        self.assertTrue(pendientes)
        reglas = GR.Reglas(TU.zona("America/Mexico_City"), personal=GR.leer_personal("Jeremy=M;Rodolfo=V"))
        filas = list(al.con.execute("SELECT * FROM mensajes ORDER BY enviado_utc, message_id"))
        turnos = [reglas.turno(g)[0] for g in GR.agrupar(filas) if g["dueno"] is None and g["mensajes"][0]["usuario"] != "Richi Esgo"]
        self.assertEqual(turnos, ["V", "M"], "Rodolfo = V y Jeremy = M")

    def test_importar_dos_veces_no_duplica(self):
        self.importar()
        r, m, al = self.importar()
        self.assertEqual(len(m), 6)


class ModoQA(Base):
    """TG_AMBIENTE=qa: una hora vale un día."""

    def entorno(self, **extra):
        return {"TG_TOKEN": TOKEN, "DB_DIR": self.raiz, "TG_CHATS": self.cadena, "TG_AMBIENTE": "qa", **extra}

    def hace(self, minutos, mid, texto="x", foto=True):
        cuando = datetime.datetime.now(TU.zona("America/Mexico_City")) - datetime.timedelta(minutes=minutos)
        self.sim.mensaje(CIERRES, mid, texto, cuando=cuando, fotos=[self.sim.foto(f"qa{mid:08d}", b"X")] if foto else None)

    def test_la_politica_se_comprime_24_veces(self):
        r = RE.desde_entorno(self.entorno())
        p = r.pol
        self.assertEqual((p.fotos_dias * 24, p.alerta_horas, p.mensajes_dias * 24, p.mantenimiento_seg, p.repetir_aviso_horas * 60),
                         (1.0, 1.0, 30.0, 150.0, 60.0))
        self.assertTrue(r.reglas.qa)
        r.al.con.close()
        prod = RE.desde_entorno({**self.entorno(), "TG_AMBIENTE": ""})
        self.assertEqual((prod.pol.fotos_dias, prod.pol.alerta_horas, prod.pol.mantenimiento_seg, prod.reglas.qa), (1.0, 24.0, 3600.0, False))
        prod.al.con.close()

    def test_otros_valores_tambien_se_comprimen(self):
        r = RE.desde_entorno(self.entorno(TG_CONSERVAR_DIAS="2", TG_ALERTA_HORAS="48"))
        self.assertEqual((r.pol.fotos_dias * 24, r.pol.alerta_horas), (2.0, 2.0))
        r.al.con.close()

    def test_una_foto_de_mas_de_una_hora_se_borra_y_una_de_media_hora_no(self):
        self.rec = self.rec_qa()
        self.hace(90, 1); self.hace(30, 2)
        self.rec.ciclo()
        self.rec.mantenimiento()
        f = {m["message_id"]: m for m in self.filas()}
        self.assertIsNone(f[1]["foto"]); self.assertIsNotNone(f[2]["foto"])

    def rec_qa(self):
        self.rec.al.con.close()
        r = RE.desde_entorno(self.entorno(TG_API_URL=self.sim.url))
        r.espacio = 0
        r.dormir = lambda s: None
        return r

    def test_lectura_simulada_hace_que_el_aviso_salga_a_la_hora(self):
        self.rec = self.rec_qa()
        self.rec.simular_lectura = True
        self.hace(90, 1, "R cierre que nunca se registró")
        self.hace(10, 2, "reciente")
        self.rec.ciclo()
        self.rec.al.latido_lectura()                                  # lo que hace correr() en cada vuelta
        self.rec.mantenimiento()
        e = self.sim.enviados
        self.assertEqual((len(e), e[0]["chat_id"]), (1, OPERACIONES))
        self.assertIn("más de 1 h", e[0]["text"]); self.assertIn("#1", e[0]["text"]); self.assertNotIn("#2", e[0]["text"])
        self.assertIsNotNone({m["message_id"]: m for m in self.filas()}[1]["foto"], "lo pendiente no se borra")
        self.rec.mantenimiento(AL.ahora_utc() + datetime.timedelta(minutes=30))
        self.assertEqual(len(self.sim.enviados), 1, "no se repite antes de una hora")
        self.rec.al.latido_lectura(AL.ahora_utc() + datetime.timedelta(minutes=62))
        self.rec.mantenimiento(AL.ahora_utc() + datetime.timedelta(minutes=65))
        self.assertEqual(len(self.sim.enviados), 2, "se repite cada hora (= cada día en producción)")

    def test_el_bucle_arranca_en_qa_y_dice_como_corre(self):
        import io, contextlib
        self.rec = self.rec_qa()
        self.rec.simular_lectura = True
        self.rec.chats = RE.leer_chats(self.cadena)
        salida = io.StringIO()
        vueltas = []
        with contextlib.redirect_stdout(salida):
            self.rec.correr(parar=lambda: (vueltas.append(1), len(vueltas) > 1)[1])
        t = salida.getvalue()
        self.assertIn("MODO QA", t); self.assertIn("1 hora = 1 día", t); self.assertIn("limpieza cada 2.5 min", t)
        self.assertTrue(self.rec.al.lectura_activa())


class Envio(Base):
    def test_mencion_con_acentos_usa_desplazamientos_utf16(self):
        self.rec.enviar(CIERRES, "¿el total de la libreta es $1,450?", responder_a=10, mencionar=(50, "José 😀 Ñandú"))
        e = self.sim.enviados[0]
        self.assertEqual(e["text"], "José 😀 Ñandú, ¿el total de la libreta es $1,450?")
        self.assertEqual(e["entities"][0]["length"], _utf16("José 😀 Ñandú"))
        self.assertEqual(e["entities"][0]["length"], 13, "el emoji cuenta como 2 unidades UTF-16")
        self.assertEqual(e["reply_parameters"]["message_id"], 10)
        self.assertEqual(self.rec.al.con.execute("SELECT responde_a FROM enviados").fetchone()[0], 10)

    def test_la_cola_de_salida_menciona_al_autor_y_guarda_el_id_del_mensaje_enviado(self):
        alias = self.rec.chats[CIERRES]["alias"]
        n = self.rec.al.encolar_salida(alias, "¿me ayudas?", responde_a=10, mencionar=(50, "José"))
        self.rec.vaciar_salida()
        e = self.sim.enviados[0]
        self.assertEqual(e["text"], "José, ¿me ayudas?")
        self.assertEqual(e["entities"][0]["user"]["id"], 50)
        fila = self.rec.al.salida(n)
        self.assertTrue(fila["enviado_utc"])
        self.assertIsNotNone(fila["message_id_enviado"])

    def test_los_botones_salen_bajo_el_mensaje(self):
        alias = self.rec.chats[OPERACIONES]["alias"]
        self.rec.al.encolar_salida(alias, "¿qué fue?", botones=[[["2 x agua", "g1:concepto:0"], ["Otro", "g1:concepto:1"]]], solo_usuario=50)
        self.rec.vaciar_salida()
        teclado = self.sim.enviados[0]["reply_markup"]["inline_keyboard"]
        self.assertEqual(teclado, [[{"text": "2 x agua", "callback_data": "g1:concepto:0"}, {"text": "Otro", "callback_data": "g1:concepto:1"}]])

    def test_un_boton_pulsado_se_guarda_se_contesta_y_deja_la_eleccion(self):
        alias = self.rec.chats[OPERACIONES]["alias"]
        self.rec.al.encolar_salida(alias, "¿qué fue?", botones=[[["2 x agua", "g1:concepto:0"]]], solo_usuario=50)
        self.rec.vaciar_salida()
        mid = self.rec.al.con.execute("SELECT message_id_enviado FROM salida").fetchone()[0]
        self.sim.boton(OPERACIONES, mid, "g1:concepto:0", etiquetas=["2 x agua", "Otro"])
        self.rec.ciclo(espera_larga=0)
        (p,) = self.rec.al.pulsaciones_nuevas(OPERACIONES, [mid])
        self.assertEqual((p["dato"], p["etiqueta"], p["usuario_id"]), ("g1:concepto:0", "2 x agua", 50))
        metodos = [m for m, _ in self.sim.peticiones]
        self.assertIn("answerCallbackQuery", metodos)
        edicion = next(d for m, d in self.sim.peticiones if m == "editMessageText")
        self.assertEqual((edicion["message_id"], edicion["text"], edicion["reply_markup"]), (mid, "¿qué fue?\n✔ 2 x agua", {"inline_keyboard": []}))

    def test_el_boton_de_otra_persona_no_se_guarda(self):
        alias = self.rec.chats[OPERACIONES]["alias"]
        self.rec.al.encolar_salida(alias, "¿qué fue?", botones=[[["2 x agua", "g1:concepto:0"]]], solo_usuario=50)
        self.rec.vaciar_salida()
        mid = self.rec.al.con.execute("SELECT message_id_enviado FROM salida").fetchone()[0]
        self.sim.boton(OPERACIONES, mid, "g1:concepto:0", usuario=(77, "Otra", "otra_g"))
        self.rec.ciclo(espera_larga=0)
        self.assertEqual(self.rec.al.pulsaciones_nuevas(OPERACIONES, [mid]), [])
        aviso = next(d for m, d in self.sim.peticiones if m == "answerCallbackQuery")
        self.assertIn("otra persona", aviso["text"])
        self.assertNotIn("editMessageText", [m for m, _ in self.sim.peticiones])

    def test_no_escribe_en_chats_no_permitidos(self):
        with self.assertRaises(ValueError):
            self.rec.enviar(OTRO, "hola")
        self.assertEqual(self.sim.enviados, [])

    def test_respeta_el_espacio_entre_mensajes_y_el_429(self):
        self.rec.enviar(CIERRES, "uno")
        self.rec.enviar(CIERRES, "dos")
        self.assertAlmostEqual(self.dormido[0], 1.05, places=1)
        self.sim.error_429 = 1
        self.rec.enviar(OPERACIONES, "error del sistema")
        self.assertIn(3.0, self.dormido, "espera lo que pide Telegram (2 s + 1)")
        self.assertEqual(len(self.sim.enviados), 3)


class SalidaInmediata(Base):
    def test_el_hilo_de_salida_manda_la_pregunta_sin_esperar_la_consulta_larga(self):
        import time as _t
        self.rec.dormir = lambda s: None
        alias = self.rec.chats[OPERACIONES]["alias"]
        parar = []
        self.rec.iniciar_emisor(lambda: bool(parar), pausa=0.02)
        self.addCleanup(lambda: parar.append(1))
        self.rec.al.encolar_salida(alias, "¿qué fue el gasto?")
        limite = _t.time() + 3
        while _t.time() < limite and not self.sim.enviados:
            _t.sleep(0.02)
        self.assertEqual(len(self.sim.enviados), 1, "salió sin que el ciclo principal tuviera que volver de Telegram")
        fila = self.rec.al.con.execute("SELECT enviado_utc, message_id_enviado FROM salida").fetchone()
        self.assertTrue(fila["enviado_utc"] and fila["message_id_enviado"])

    def test_con_el_hilo_de_salida_el_ciclo_ya_no_vacia_la_cola(self):
        self.rec._emisor = object()
        self.rec.al.encolar_salida(self.rec.chats[OPERACIONES]["alias"], "uno")
        self.rec.ciclo(espera_larga=0)
        self.assertEqual(self.sim.enviados, [])

    def test_el_primer_mensaje_tras_un_silencio_sale_al_instante_y_una_rafaga_se_espacia_poco(self):
        self.rec.enviar(OPERACIONES, "uno")
        self.assertEqual(self.dormido, [], "sin espera la primera vez")
        self.rec.enviar(OPERACIONES, "dos")
        self.assertAlmostEqual(self.dormido[0], 1.05, places=2)
        self.assertLess(sum(self.dormido), 2)

    def test_no_pasa_de_unos_18_mensajes_por_minuto(self):
        for i in range(19):
            self.rec.enviar(OPERACIONES, f"m{i}")
        self.assertGreaterEqual(sum(self.dormido), 40, "el mensaje 19 espera a que pase el minuto")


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
