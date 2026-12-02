"""Receptor: sondea a Telegram, guarda lo de los chats permitidos y ofrece `enviar` para escribir en ellos."""
import datetime
import json
import os
import re
import sys
import threading
import time
import urllib.error

import config as CF
import logs as LG
import monitor

from . import almacen as AL
from . import turnos as TU
from . import grupos as GR
from .api import ErrorTelegram, TelegramAPI

ADJUNTOS = ("photo", "document", "video", "video_note", "voice", "audio", "animation", "sticker")


def log(texto):
    linea = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {texto}"
    print(linea, flush=True)
    LG.anotar("telegram", linea)          # también al archivo <datos>/logs (lo lee la pantalla Salud del sistema)


def leer_chats(texto):
    """'-1001=cierres:cierre,gasto,pago;-1002=operaciones:gasto' -> {-1001: {'alias': 'cierres', 'tipos': [...]}, ...}"""
    chats = {}
    for parte in filter(None, (p.strip() for p in (texto or "").split(";"))):
        m = re.fullmatch(r"(-?\d+)=([\w-]+)(?::([\w,]*))?", parte)
        if not m:
            raise ValueError(f"TG_CHATS: no entiendo «{parte}» (usa id=alias:tipo1,tipo2;id2=alias2:tipo)")
        chats[int(m.group(1))] = {"alias": m.group(2), "tipos": [t for t in (m.group(3) or "").split(",") if t]}
    return chats


def duracion(horas):
    return f"{horas / 24:g} día(s)" if horas >= 24 else f"{horas:g} h"


class Politica:
    """Cuánto se guarda y cuándo se avisa. Los valores por omisión son los de producción.
    `escala` > 1 comprime el tiempo para probar (QA: 24 = una hora vale un día)."""

    def __init__(self, fotos_dias=1.0, mensajes_dias=30.0, tope_fotos_mb=1024, alerta_horas=None, alias_alertas="operaciones", escala=1.0):
        self.escala = escala
        self.fotos_dias = fotos_dias / escala                # una foto ya procesada no se conserva más de esto
        self.mensajes_dias = mensajes_dias / escala          # el texto y los datos del mensaje (pesan casi nada)
        self.tope_fotos_mb = tope_fotos_mb
        self.alerta_horas = (alerta_horas if alerta_horas is not None else fotos_dias * 24) / escala   # sin registrar más de esto = algo anda mal
        self.alias_alertas = alias_alertas                   # el chat donde se avisa (alias en TG_CHATS)
        self.mantenimiento_seg = 3600 / escala               # cada cuánto se limpia y se revisa lo pendiente
        self.repetir_aviso_horas = 24 / escala               # mientras algo siga pendiente, el aviso se repite con esta frecuencia


class Receptor:
    def __init__(self, api, almacen, chats, zona, dormir=time.sleep, reloj=time.monotonic, espacio_envios=1.05, politica=None, reglas=None,
                 simular_lectura=False, maximo_por_minuto=18):
        self.api, self.al, self.chats, self.zona = api, almacen, chats, zona
        self.pol = politica or Politica()
        self.reglas = reglas or GR.Reglas(zona)
        self.simular_lectura = simular_lectura               # solo QA: finge que la lectura con Claude está viva para probar los avisos
        self.dormir, self.reloj, self.espacio = dormir, reloj, espacio_envios
        self._ultimo_envio = {}
        self._recientes = {}                                 # chat -> cuándo se mandaron sus últimos mensajes (Telegram permite unos 20 por minuto por grupo)
        self.maximo_por_minuto = maximo_por_minuto
        self._candado_envio = threading.Lock()               # un solo envío a la vez (el hilo de salida y el de mantenimiento comparten el límite)
        self._emisor = None                                  # el hilo que vacía la cola de salida; mientras corre, `ciclo` ya no la vacía

    # ---------- recibir
    def _datos(self, msg, update_id, es_edicion):
        chat = msg["chat"]
        grupo = self.chats[chat["id"]]["alias"]
        adj, file_id = None, None
        if msg.get("photo"):
            adj, file_id = "photo", max(msg["photo"], key=lambda p: (p.get("file_size") or 0, p.get("width", 0) * p.get("height", 0)))["file_id"]
        elif (msg.get("document") or {}).get("mime_type", "").startswith("image/"):
            adj, file_id = "document", msg["document"]["file_id"]
        else:
            adj = next((a for a in ADJUNTOS if msg.get(a)), None)
            if adj in ("voice", "audio"):
                file_id = msg[adj].get("file_id")                 # las notas de voz se descargan para transcribirlas
        enviado = datetime.datetime.fromtimestamp(msg["date"], datetime.timezone.utc)
        editado = datetime.datetime.fromtimestamp(msg["edit_date"], datetime.timezone.utc) if msg.get("edit_date") else None
        usuario = msg.get("from") or {}
        nombre = " ".join(filter(None, [usuario.get("first_name"), usuario.get("last_name")])) or usuario.get("username")
        return {"chat_id": chat["id"], "message_id": msg["message_id"], "grupo": grupo, "update_id": update_id,
                "enviado_utc": AL.iso(enviado), "enviado_local": enviado.astimezone(self.zona).strftime("%Y-%m-%d %H:%M:%S"),
                "usuario_id": usuario.get("id"), "usuario": nombre, "username": usuario.get("username"),
                "texto": msg.get("text") or msg.get("caption") or "", "adjunto": adj, "file_id": file_id, "foto": None, "foto_error": None,
                "media_group_id": msg.get("media_group_id"), "responde_a": (msg.get("reply_to_message") or {}).get("message_id"),
                "editado": 1 if es_edicion else 0, "editado_utc": AL.iso(editado) if editado else (AL.iso(enviado) if es_edicion else None)}

    def _descargar(self, d):
        if not d["file_id"]:
            return
        try:
            datos = self.api.archivo(d["file_id"])
        except (ErrorTelegram, urllib.error.URLError, OSError) as e:
            d["foto_error"] = f"{type(e).__name__}: {e}"[:200]
            return
        if datos is None:
            d["foto_error"] = "grande: pesa más de 20 MB y Telegram no deja descargarla"
            return
        carpeta = os.path.join("fotos", str(d["chat_id"]))
        os.makedirs(self.al.ruta_foto(carpeta), exist_ok=True)
        extension = {"voice": "ogg", "audio": "mp3"}.get(d.get("adjunto"), "jpg")
        ruta = os.path.join(carpeta, f"{d['message_id']}_{d['file_id'][-8:]}.{extension}")
        with open(self.al.ruta_foto(ruta), "wb") as f:
            f.write(datos)
        d["foto"] = ruta

    def _boton(self, cb):
        """Alguien pulsó un botón de un mensaje del bot: se guarda para la lectura, se le quita el «cargando» y el mensaje se queda con su elección."""
        msg = cb.get("message") or {}
        chat_id, mid, quien = (msg.get("chat") or {}).get("id"), msg.get("message_id"), cb.get("from") or {}

        def contestar(texto=None):
            try:
                self.api.responder_boton(cb["id"], texto)
            except (ErrorTelegram, urllib.error.URLError, OSError):
                pass                                              # un botón viejo ya no se puede contestar: no importa
        if chat_id not in self.chats or mid is None:
            return contestar()
        s = self.al.salida_por_mensaje(self.chats[chat_id]["alias"], mid)
        if s and s["solo_usuario"] and quien.get("id") != s["solo_usuario"]:
            return contestar("Esta pregunta es de otra persona.")
        dato = cb.get("data") or ""
        etiqueta = next((b["text"] for fila in (msg.get("reply_markup") or {}).get("inline_keyboard", []) for b in fila if b.get("callback_data") == dato), dato)
        self.al.guardar_pulsacion(chat_id, mid, dato, etiqueta, quien.get("id"))
        contestar()
        try:
            self.api.editar(chat_id, mid, f"{msg.get('text') or ''}\n✔ {etiqueta}", msg.get("entities"))
        except (ErrorTelegram, urllib.error.URLError, OSError):
            pass

    def procesar(self, upd):
        if upd.get("callback_query"):
            return self._boton(upd["callback_query"])
        msg, es_edicion = upd.get("message"), False
        if not msg:
            msg, es_edicion = upd.get("edited_message"), True
        if not msg:
            return
        chat = msg["chat"]
        if chat["id"] not in self.chats:
            if self.al.es_chat_nuevo(chat["id"]):
                log(f"Chat NO configurado: id={chat['id']} «{chat.get('title') or chat.get('username') or chat.get('first_name')}» "
                    f"({chat.get('type')}). Su contenido se descarta. Para usarlo agrégalo a TG_CHATS.")
            self.al.chat_visto(chat["id"], chat.get("title") or chat.get("username") or chat.get("first_name"), chat.get("type"))
            return
        if (msg.get("from") or {}).get("is_bot"):
            return
        d = self._datos(msg, upd["update_id"], es_edicion)
        previo = self.al.mensaje(d["chat_id"], d["message_id"])
        if previo and upd["update_id"] <= previo["update_id"]:
            return                                               # esta actualización ya se aplicó (reinicio a medias)
        if previo and not es_edicion:
            return
        if previo is None or previo["file_id"] != d["file_id"]:
            self._descargar(d)
        else:
            d["foto"], d["foto_error"] = previo["foto"], previo["foto_error"]
        if previo:
            self.al.guardar_edicion(previo, d)
        else:
            self.al.guardar_nuevo(d)

    def ciclo(self, espera_larga=30):
        """Una vuelta: pide lo nuevo, lo guarda y solo entonces confirma el último update_id."""
        desde = self.al.ultimo_update() + 1
        lote = self.api.actualizaciones(desde, espera_larga)
        for upd in lote:
            self.procesar(upd)
        if lote:
            self.al.guardar_ultimo_update(max(u["update_id"] for u in lote))
        self.reintentar_fotos()
        if self._emisor is None:
            self.vaciar_salida()
        return len(lote)

    def vaciar_salida(self, limite=5, almacen=None):
        """Escribe lo que la lectura pidió (avisos, preguntas) en el chat que corresponda a cada alias. Un fallo no detiene la recepción.
        Devuelve cuántos mensajes salieron (o fallaron). `almacen`: la conexión del hilo que lo llama (cada hilo usa la suya)."""
        al = almacen or self.al
        hechos = 0
        for s in al.salidas_pendientes(limite):
            hechos += 1
            chat = next((i for i, c in self.chats.items() if c["alias"] == s["alias"]), None)
            if chat is None:
                al.marcar_salida(s["id"], error=f"no hay un chat con alias «{s['alias']}» en TG_CHATS")
                continue
            try:
                botones = json.loads(s["botones"]) if s.get("botones") else None
                r = self.enviar(chat, s["texto"], s["responde_a"], tuple(json.loads(s["mencionar"])) if s["mencionar"] else None, *([botones] if botones else []),
                                **({"almacen": al} if al is not self.al else {}))
                al.marcar_salida(s["id"], message_id=(r or {}).get("message_id"))
            except ErrorTelegram as e:
                log(f"AVISO: no se pudo enviar un mensaje a «{s['alias']}»: {e}")
                al.marcar_salida(s["id"], error=str(e))
            except (urllib.error.URLError, OSError, TimeoutError) as e:
                log(f"AVISO: sin conexión para enviar a «{s['alias']}» ({type(e).__name__}: {e}); se reintenta.")
                break                                            # el mensaje sigue en la cola; se intenta de nuevo en la siguiente vuelta
        return hechos

    def iniciar_emisor(self, parar=lambda: False, pausa=0.25):
        """Arranca el hilo que escribe en los chats lo que la lectura va dejando en la cola de salida, sin esperar a que termine la
        consulta larga a Telegram (hasta 30 s): una pregunta del bot sale en una fracción de segundo."""
        if self._emisor is not None:
            return self._emisor
        carpeta, fotos = self.al.carpeta, self.al.raiz_fotos

        def vuelta():
            propio = AL.Almacen(carpeta, fotos)                  # SQLite no comparte conexiones entre hilos: este hilo abre la suya
            while not parar():
                try:
                    if not self.vaciar_salida(almacen=propio):
                        time.sleep(pausa)
                except Exception as e:                           # el hilo de salida nunca se cae
                    log(f"ERROR al enviar mensajes pendientes ({type(e).__name__}: {e})")
                    time.sleep(1)
        self._emisor = threading.Thread(target=vuelta, name="emisor", daemon=True)
        self._emisor.start()
        return self._emisor

    def reintentar_fotos(self):
        for m in self.al.fotos_sin_descargar():
            d = {"file_id": m["file_id"], "chat_id": m["chat_id"], "message_id": m["message_id"], "adjunto": m["adjunto"], "foto": None, "foto_error": None}
            self._descargar(d)
            if d["foto"] or d["foto_error"]:
                self.al.poner_foto(m["chat_id"], m["message_id"], d["foto"], d["foto_error"])

    # ---------- escribir
    def _esperar_turno(self, chat_id):
        """Cuánto hay que esperar para escribir en ese chat sin pasar del ritmo que acepta Telegram: un mensaje cada ~1 s y unos 18 por minuto.
        Una ráfaga corta sale sin demora; el primer mensaje tras un rato de silencio sale al instante."""
        ahora = self.reloj()
        recientes = [t for t in self._recientes.get(chat_id, []) if ahora - t < 60]
        self._recientes[chat_id] = recientes
        falta = self._ultimo_envio.get(chat_id, -1e9) + self.espacio - ahora
        if len(recientes) >= self.maximo_por_minuto:
            falta = max(falta, recientes[0] + 60 - ahora)
        return falta

    def enviar(self, chat_id, texto, responder_a=None, mencionar=None, botones=None, almacen=None):
        """Escribe en un chat permitido, respetando el ritmo que acepta Telegram (ver `_esperar_turno`)."""
        if chat_id not in self.chats:
            raise ValueError(f"El chat {chat_id} no está en la lista permitida; no se le escribe.")
        with self._candado_envio:
            falta = self._esperar_turno(chat_id)
            if falta > 0:
                self.dormir(falta)
            for intento in range(3):
                try:
                    r = self.api.enviar(chat_id, texto, responder_a, mencionar, *([botones] if botones else []))
                    break
                except ErrorTelegram as e:
                    if e.codigo == 429 and intento < 2:
                        self.dormir((e.reintentar_en or 5) + 1)
                        continue
                    raise
            self._ultimo_envio[chat_id] = self.reloj()
            self._recientes.setdefault(chat_id, []).append(self._ultimo_envio[chat_id])
        (almacen or self.al).registrar_envio(chat_id, r.get("message_id"), responder_a, texto)
        return r

    # ---------- vida del servicio
    def latido(self):
        with open(os.path.join(self.al.carpeta, "vivo"), "w") as f:
            f.write(str(int(time.time())))

    # ---------- limpieza y avisos (cada hora)
    def mantenimiento(self, ahora=None):
        """Borra lo que ya no hace falta y avisa si algo lleva demasiado sin registrarse.
        Si la lectura con Claude no está viva, nadie va a procesar nada: se aplica la edad a todo, no solo a lo procesado."""
        ahora = ahora or AL.ahora_utc()
        sin_lectura = not self.al.lectura_activa(ahora)
        fotos = self.al.purgar_fotos(self.pol.fotos_dias * 24, ahora, todo=sin_lectura)
        if fotos:
            log(f"Limpieza: se borraron {fotos} fotos con más de {duracion(self.pol.fotos_dias * 24)}" + (" (la lectura no está activa)" if sin_lectura else ""))
        n = self.al.purgar(self.pol.mensajes_dias, ahora, todo=sin_lectura)
        if n:
            log(f"Limpieza: se borraron {n} mensajes con más de {duracion(self.pol.mensajes_dias * 24)}")
        borradas, tam = self.al.purgar_por_tamano(self.pol.tope_fotos_mb * 1024 * 1024, todo=sin_lectura)
        if borradas:
            log(f"Tope de espacio: se borraron {borradas} fotos; las fotos ocupan {tam / 1048576:.0f} MB")
        elif tam > self.pol.tope_fotos_mb * 1048576:
            log(f"AVISO: las fotos ocupan {tam / 1048576:.0f} MB (tope {self.pol.tope_fotos_mb} MB) y todas están pendientes de registrar.")
        if not sin_lectura:
            self.avisar_pendientes(ahora)

    def _chat_alertas(self):
        return next((i for i, c in self.chats.items() if c["alias"] == self.pol.alias_alertas), None)

    def avisar_pendientes(self, ahora=None):
        """Un solo mensaje, en el chat de operaciones, con lo que lleva más de `alerta_horas` sin registrarse como cierre o gasto.
        Se manda cuando aparece algo nuevo y se repite una vez al día mientras siga pendiente. Devuelve cuántos menciona."""
        ahora = ahora or AL.ahora_utc()
        vencidos = self.al.sin_registrar_vencidos(self.pol.alerta_horas, ahora)
        if not vencidos:
            return 0
        ultimo = self.al.estado_valor("ultimo_aviso_pendientes")
        repetir = ultimo is None or ultimo < AL.iso(ahora - datetime.timedelta(hours=self.pol.repetir_aviso_horas))
        if not (repetir or any(not m["alertado_utc"] for m in vencidos)):
            return 0
        chat = self._chat_alertas()
        if chat is None:
            log(f"AVISO: hay {len(vencidos)} mensajes sin registrar pero no hay un chat «{self.pol.alias_alertas}» en TG_CHATS para avisar.")
            return 0
        self.enviar(chat, self.texto_aviso(vencidos))
        self.al.marcar_alertados(vencidos, ahora)
        self.al.guardar_estado("ultimo_aviso_pendientes", AL.iso(ahora))
        return len(vencidos)

    def texto_aviso(self, vencidos, maximo=10):
        horas = f"{self.pol.alerta_horas:g}"
        lineas = [f"AVISO: {len(vencidos)} mensaje(s) llevan más de {horas} h sin registrarse como cierre o gasto en el tablero. "
                  "Algo no está funcionando; hay que revisarlo."]
        for m in vencidos[:maximo]:
            texto = " ".join((m["texto"] or "").split())
            texto = (texto[:60] + "…") if len(texto) > 60 else texto
            que = {"photo": "foto", "document": "imagen", "voice": "audio"}.get(m["adjunto"], m["adjunto"] or "texto")
            motivo = m["error_lectura"] or "sin detalle del error: revisa el registro de lector-telegram"
            lineas.append(f"• {m['enviado_local'][:16]} · {m['grupo']} · {m['usuario'] or '?'} · {que} #{m['message_id']}"
                          + (f" «{texto}»" if texto else "") + f"\n  Motivo: {motivo}")
        if len(vencidos) > maximo:
            lineas.append(f"… y {len(vencidos) - maximo} más.")
        lineas.append("Las fotos de estos mensajes se conservan hasta que se registren.")
        return "\n".join(lineas)

    def conectar(self, parar=lambda: False):
        """getMe con reintentos: si no hay red o el token falla, no se cae; avisa con claridad y sigue intentando."""
        espera = 1
        while True:
            try:
                return self.api.quien_soy()
            except ErrorTelegram as e:
                log("ERROR: Telegram rechazó el token (401). Revisa TG_TOKEN." if e.codigo == 401 else f"ERROR de Telegram al conectar: {e}")
                self.dormir(e.reintentar_en or min(espera * 5, 60))
            except (urllib.error.URLError, OSError, TimeoutError) as e:
                motivo = getattr(e, "reason", e)
                pista = (" Parece un problema de DNS del contenedor: agrega «dns: [1.1.1.1, 8.8.8.8]» al servicio lector-telegram del compose."
                         if "name resolution" in str(motivo).lower() or "gaierror" in repr(motivo).lower() else "")
                log(f"AVISO: no se puede llegar a Telegram ({motivo}); reintento en {espera} s.{pista}")
                self.dormir(espera)
            espera = min(espera * 2, 60)
            if parar():
                return {}

    def correr(self, parar=lambda: False):
        LG.marcar_inicio("telegram")
        yo = self.conectar(parar)
        permitidos = ", ".join(f"{c['alias']} ({i})" for i, c in self.chats.items()) or "ninguno"
        log(f"Conectado como @{yo.get('username')}. Chats permitidos: {permitidos}")
        if self.pol.escala != 1:
            log(f"MODO QA: el tiempo corre {self.pol.escala:g} veces más rápido (1 hora = 1 día). Turnos: marca J = M, marca R = V; "
                f"sin marca, minutos 40 a 50 de cada hora = V.")
        if self.simular_lectura:
            log("MODO QA: se finge que la lectura con Claude está viva; los mensajes quedan pendientes y se probarán los avisos.")
        log(f"Retención: fotos {duracion(self.pol.fotos_dias * 24)}, mensajes {duracion(self.pol.mensajes_dias * 24)}, tope de fotos {self.pol.tope_fotos_mb} MB; "
            f"aviso si algo lleva más de {duracion(self.pol.alerta_horas)} sin registrarse (chat «{self.pol.alias_alertas}»); "
            f"limpieza cada {duracion(self.pol.mantenimiento_seg / 3600) if self.pol.mantenimiento_seg >= 3600 else f'{self.pol.mantenimiento_seg / 60:g} min'}.")
        if not self.chats:
            log("AVISO: TG_CHATS está vacío; solo se registran los chats que escriban al bot para que puedas configurarlos.")
        espera, ultimo_mant = 1, 0
        monitor.iniciar(os.environ, salud, log, parar=parar)
        self.iniciar_emisor(parar)
        while not parar():
            try:
                self.ciclo()
                self.latido()
                if self.simular_lectura:
                    self.al.latido_lectura()
                espera = 1
                if time.time() - ultimo_mant > self.pol.mantenimiento_seg:
                    ultimo_mant = time.time()
                    self.mantenimiento()
            except ErrorTelegram as e:
                if e.codigo == 409:
                    log("ERROR: otro programa está leyendo los mensajes con este mismo token (conflicto 409). Revisa que no haya dos "
                        "receptores con el mismo bot, por ejemplo producción y QA.")
                elif e.codigo == 401:
                    log("ERROR: Telegram rechazó el token (401). Revisa TG_TOKEN.")
                else:
                    log(f"ERROR de Telegram: {e}")
                self.dormir(e.reintentar_en or min(espera, 60)); espera = min(espera * 2, 60)
            except (urllib.error.URLError, OSError, TimeoutError) as e:
                log(f"AVISO: sin conexión con Telegram ({type(e).__name__}: {e}); reintento en {espera} s")
                self.dormir(espera); espera = min(espera * 2, 60)


AMBIENTES = ("produccion", "producción", "prod", "qa")


def es_qa(entorno=os.environ):
    """TG_AMBIENTE: «produccion» (por omisión) o «qa». Otro texto se toma como producción, con aviso (casi seguro es un error de escritura)."""
    valor = CF.texto("TG_AMBIENTE", "produccion", entorno).lower()
    if valor not in AMBIENTES:
        log(f"AVISO: TG_AMBIENTE=«{valor}» no es «produccion» ni «qa»; se toma como producción.")
    return valor == "qa"


def desde_entorno(entorno=os.environ):
    token = CF.texto("TG_TOKEN", "", entorno)
    if not token:
        raise SystemExit("Falta TG_TOKEN (el token del bot de este ambiente).")
    carpeta = os.path.join(CF.texto("DB_DIR", "/datos", entorno), "telegram")
    api = TelegramAPI(token, CF.texto("TG_API_URL", "https://api.telegram.org", entorno))
    almacen = AL.Almacen(carpeta, entorno.get("TG_FOTOS_DIR") or None)
    qa = es_qa(entorno)
    pol = Politica(escala=24.0 if qa else 1.0, fotos_dias=float(entorno.get("TG_CONSERVAR_DIAS") or 1), mensajes_dias=float(entorno.get("TG_CONSERVAR_MENSAJES_DIAS") or 30),
                   tope_fotos_mb=int(entorno.get("TG_FOTOS_MAX_MB") or 1024),
                   alerta_horas=float(entorno["TG_ALERTA_HORAS"]) if entorno.get("TG_ALERTA_HORAS") else None,
                   alias_alertas=entorno.get("TG_ALERTAS_ALIAS") or "operaciones")
    zona = TU.zona(CF.texto("TZ", "America/Mexico_City", entorno))
    return Receptor(api, almacen, leer_chats(entorno.get("TG_CHATS", "")), zona, politica=pol, reglas=reglas_desde_entorno(entorno),
                    simular_lectura=qa and (entorno.get("TG_QA_SIMULAR_LECTURA") or "").strip().lower() in ("1", "si", "sí", "true"))


def reglas_desde_entorno(entorno=os.environ):
    qa = CF.texto("TG_AMBIENTE", "produccion", entorno).lower() == "qa"
    ventana = float(entorno.get("TG_VENTANA_MIN") or GR.VENTANA_SEG / 60) * 60
    ruta_db = os.path.join(CF.texto("DB_DIR", "/datos", entorno), CF.texto("DB_FILE", "kpis.db", entorno))
    return GR.Reglas(TU.zona(CF.texto("TZ", "America/Mexico_City", entorno)), qa=qa, personal=GR.leer_personal(entorno.get("TG_TURNOS_PERSONAL", "")),
                     ventana_seg=ventana, ruta_db=ruta_db)


def salud(entorno=os.environ, maximo=180):
    ruta = os.path.join(CF.texto("DB_DIR", "/datos", entorno), "telegram", "vivo")
    try:
        return time.time() - os.path.getmtime(ruta) < maximo
    except OSError:
        return False
