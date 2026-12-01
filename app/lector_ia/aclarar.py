"""Conversación del bot con el autor de un cierre que quedaría en ROJO: antes de dejarlo así se le pregunta qué pasó.

Motivos que se preguntan (código -> qué se pide):
  falta_libreta / falta_sistema   la foto que falta
  libreta_no_cuadra               corregir y mandar de nuevo la foto (si manda fotos nuevas se validan otra vez)
  membresias_superan, excedente   explicar la diferencia (o, en las membresías, mandar la foto corregida). Si el reporte ya trae una explicación, no se pregunta
  repetido_monto                  ya existe un cierre de esa fecha y turno con otro monto: ¿es de otra fecha? (si el autor dice la fecha, se usa esa)
  fecha_desconocida_repetido      la fecha no se ve y ya existe un cierre: ¿de qué fecha es?

Flujo (el mismo de toda aclaración): pregunta -> a los 20 min un recordatorio -> a los 40 min sin respuesta se registra con lo que hay, en rojo, con la nota.
Si responde se vuelve a evaluar; solo si mandó fotos nuevas y sigue sin cuadrar se pregunta una segunda vez (máximo 2 preguntas por reporte).
Lo que el autor escribe queda en observaciones; las fotos nuevas sustituyen a las del mismo tipo (libreta o sistema) y se reinicia la validación.
Este módulo solo lleva los tiempos y los mensajes; las cuentas las sigue haciendo el código fijo (conciliar.py / proceso.py).
"""
import datetime
import json

from lector_tg import almacen as AL
from lector_tg import grupos as GR

PRIORIDAD = ("falta_libreta", "falta_sistema", "libreta_no_cuadra", "membresias_superan", "excedente", "repetido_monto", "fecha_desconocida_repetido")
SE_EXPLICAN = ("excedente", "membresias_superan")          # si el reporte ya trae una explicación, se registra con ella sin preguntar
RECORDATORIO_MIN = 20
VENCE_MIN = 40
MAX_RONDAS = 2
QUIETUD_SEG = 45                                            # el autor terminó de mandar su respuesta si pasa este tiempo sin mensajes nuevos
MAX_NOTA = 300
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre")


def fecha_humana(texto):
    d = datetime.date.fromisoformat(str(texto))
    return f"{d.day} de {MESES[d.month - 1]}"


def elegir_motivo(cierres):
    """-> (cierre, motivo) del primer cierre en rojo que tenga un motivo preguntable; None si no hay."""
    for c in cierres:
        if c.get("estado_final") != "rojo":
            continue
        por_codigo = {m["codigo"]: m for m in c.get("motivos_rojo", [])}
        for codigo in PRIORIDAD:
            if codigo in por_codigo:
                return c, por_codigo[codigo]
    return None


def _base(cierre):
    t = "matutino" if cierre["turno"] == "M" else "vespertino"
    return f"el cierre del turno {t} del {fecha_humana(cierre['fecha'])}"


def _detalle(motivo):
    return " ".join(motivo["texto"].split()).rstrip(".")


def redactar_pregunta(motivo, cierre, segunda=False):
    """Texto de la pregunta (sin el nombre: el nombre lo pone la mención). Una sola pregunta concreta."""
    cod, base = motivo["codigo"], _base(cierre)
    if segunda:
        return (f"con lo que me mandaste todavía hay una diferencia en {base}: {_detalle(motivo)}. "
                "¿Puedes revisarlo y mandarme otra vez la foto corregida (o explicarme qué pasó)?")
    if cod == "falta_libreta":
        return f"no me llegó la foto de la libreta de {base}. ¿Me la puedes mandar por aquí, por favor?"
    if cod == "falta_sistema":
        return f"no me llegó la foto de la pantalla del sistema de {base}. ¿Me la puedes mandar por aquí, por favor?"
    if cod == "libreta_no_cuadra":
        return (f"en {base} la libreta no cuadra con el sistema: {_detalle(motivo)}. "
                "¿Puedes corregirla y mandarme de nuevo la foto de la libreta (y la del sistema si cambió)?")
    if cod == "membresias_superan":
        return f"en {base} las membresías de la libreta superan el total del sistema. ¿Me lo explicas o me mandas la foto corregida?"
    if cod == "excedente":
        return (f"en {base} el efectivo no cuadra: {_detalle(motivo)}. "
                "¿Me explicas a qué se debe (cambio, un gasto, un error) para dejarlo anotado?")
    if cod == "repetido_monto":
        return (f"ya existe un cierre del turno {'matutino' if cierre['turno'] == 'M' else 'vespertino'} del {fecha_humana(cierre['fecha'])} con otro monto. "
                "¿Este cierre es de otra fecha? Si es así dime de qué día; si no, cuéntame qué pasó.")
    return (f"no se distingue la fecha en las fotos de este cierre y ya existe uno del turno {'matutino' if cierre['turno'] == 'M' else 'vespertino'} "
            f"del {fecha_humana(cierre['fecha'])}. ¿De qué fecha es?")


def redactar_recordatorio(cierre):
    return f"sigo esperando tu respuesta sobre {_base(cierre)}. ¿Me ayudas con eso, por favor?"


def redactar_sin_respuesta(cierre):
    return (f"no tuve respuesta sobre {_base(cierre)}, así que lo registré con lo que había; queda marcado en rojo para revisarlo en el tablero.")


def redactar_gracias(cierre, estado):
    return f"gracias, ya quedó registrado {_base(cierre)} (estado: {ESTADOS.get(estado, estado)})."


ESTADOS = {"verde": "consistente", "amarillo": "inconsistente", "rojo": "error"}


def _con_nombre(nombre, usuario_id, texto):
    """-> (texto, mencionar). Con id de Telegram la mención va enlazada; si no, el nombre se escribe al inicio."""
    if usuario_id:
        return texto, (usuario_id, nombre or "")
    return (f"{nombre}, {texto}" if nombre else texto[:1].upper() + texto[1:]), None


def fecha_del_autor(ejecutor, textos, hoy):
    """Fecha (datetime.date) que el autor dice en sus mensajes, o None. Se la pide a Claude (solo texto) y se valida: no futura y de los últimos 60 días."""
    texto = " / ".join(t.strip() for t in textos if t and t.strip())
    if not texto or ejecutor is None or not hasattr(ejecutor, "preguntar"):
        return None
    prompt = (f"Hoy es {hoy.isoformat()}. Una persona del gimnasio explica de qué FECHA es un cierre de caja. Su(s) mensaje(s):\n«{texto}»\n\n"
              'Responde SOLO con un objeto JSON: {"fecha": "AAAA-MM-DD"} si dice o permite saber una fecha concreta (calcula «ayer», «antier», «el lunes», etc. '
              'respecto a hoy; si solo dice día y mes usa el año que da la fecha más reciente que no sea futura), o {"fecha": null} si no menciona ninguna fecha.')
    try:
        f = datetime.date.fromisoformat(str((ejecutor.preguntar(prompt) or {}).get("fecha")))
    except Exception:
        return None
    return f if hoy - datetime.timedelta(days=60) <= f <= hoy else None


def decir(almacen, chats, chat_id, texto, autor, responde_a, botones=None):
    """Pone en la cola de salida un mensaje al autor (el receptor lo escribe en el chat, respondiendo a su mensaje y mencionándolo).
    Con `botones` (filas de [etiqueta, dato]) salen bajo el mensaje y solo le valen al autor."""
    texto, mencionar = _con_nombre(autor.get("nombre"), autor.get("id"), texto)
    return almacen.encolar_salida(chats[chat_id]["alias"], texto, responde_a, mencionar, botones, autor.get("id") if botones else None)


class Aclaraciones:
    def __init__(self, almacen, chats, zona, reloj=AL.ahora_utc):
        self.al, self.chats, self.zona, self.reloj = almacen, chats, zona, reloj
        self.voz_pendiente = lambda m: False                               # la lectura en vivo pone aquí «¿esta nota de voz aún no se transcribe?»

    # ---------- mensajes del bot
    def decir(self, chat_id, texto, autor, responde_a):
        return decir(self.al, self.chats, chat_id, texto, autor, responde_a)

    def preguntar(self, grupo, cierre, motivo, conv, ahora):
        """Abre (o continúa con una segunda pregunta) la conversación del reporte. Devuelve el texto de la pregunta."""
        primero = grupo["mensajes"][0]
        datos = (conv or {}).get("datos") or {}
        ronda = ((conv or {}).get("ronda") or 0) + 1
        nombre = (primero["usuario"] or "").split()
        datos.update({"autor": {"id": primero["usuario_id"], "nombre": nombre[0] if nombre else "", "username": primero["username"]},
                      "originales": [m["message_id"] for m in grupo["mensajes"]], "codigo": motivo["codigo"],
                      "cierre": {"fecha": str(cierre["fecha"]), "turno": cierre["turno"], "clave": f"{cierre['pantalla'] or ''}|{cierre['libreta'] or ''}"},
                      "preguntados": datos.get("preguntados", []) + [motivo["codigo"]], "en_ronda": [], "foto_en_ronda": False, "recordatorio": None})
        datos.setdefault("reclamados", [])
        datos.setdefault("bot_ids", [])
        texto = redactar_pregunta(motivo, cierre, segunda=ronda > 1)
        datos["pregunta"] = {"salida_id": self.decir(grupo["chat_id"], texto, datos["autor"], primero["message_id"])}
        self.al.aclaracion_guardar(grupo["chat_id"], primero["message_id"], "esperando", ronda, datos, ahora)
        return texto

    # ---------- lo que el autor contestó
    def filas_reclamadas(self, conv):
        return [f for f in (self.al.mensaje(conv["chat_id"], i) for i in conv["datos"].get("reclamados", [])) if f]

    def textos_del_autor(self, conv):
        return [f["texto"].strip() for f in self.filas_reclamadas(conv) if (f["texto"] or "").strip()]

    def notas(self, conv):
        """Frases que se agregan a las observaciones del cierre."""
        d = conv["datos"]
        nombre = d["autor"].get("nombre") or "el autor"
        return [f"Aclaración de {nombre}: «{t[:MAX_NOTA]}»" for t in self.textos_del_autor(conv)] + list(d.get("notas", []))

    def cerrar(self, conv, ahora):
        self.al.aclaracion_guardar(conv["chat_id"], conv["clave"], "cerrada", conv["ronda"], conv["datos"], ahora)

    def avisar_cierre(self, conv, cierre_txt, estado, vencida):
        """Mensaje final al autor, una vez registrado el cierre."""
        d = conv["datos"]
        txt = redactar_sin_respuesta(cierre_txt) if vencida else redactar_gracias(cierre_txt, estado)
        self.decir(conv["chat_id"], txt, d["autor"], d["originales"][0])

    # ---------- el paso del tiempo y las respuestas
    def avanzar(self, ahora, log=print):
        for conv in self.al.aclaraciones_esperando():
            try:
                self._avanzar_una(conv, ahora, log)
            except Exception as e:                                         # una conversación con problemas no detiene a las demás
                log(f"ERROR en una aclaración ({type(e).__name__}: {e}); se registra el cierre con lo que hay.")
                conv["datos"].setdefault("notas", []).append("No se pudo completar la aclaración con el autor.")
                self.al.aclaracion_guardar(conv["chat_id"], conv["clave"], "vencida", conv["ronda"], conv["datos"], ahora)

    def _ids_bot(self, d):
        for k in ("pregunta", "recordatorio"):
            if d.get(k):
                s = self.al.salida(d[k]["salida_id"])
                if s and s["message_id_enviado"] and s["message_id_enviado"] not in d["bot_ids"]:
                    d["bot_ids"].append(s["message_id_enviado"])

    def _avanzar_una(self, conv, ahora, log):
        d, chat = conv["datos"], conv["chat_id"]
        salida = self.al.salida(d["pregunta"]["salida_id"])
        if salida is None or salida["error"]:
            d.setdefault("notas", []).append("No se pudo enviar la pregunta al autor.")
            self.al.aclaracion_guardar(chat, conv["clave"], "vencida", conv["ronda"], d, ahora)
            return
        if not salida["enviado_utc"]:
            return                                                         # el receptor todavía no la manda
        enviada = salida["enviado_utc"]
        self._ids_bot(d)
        propios = set(d["originales"]) | set(d["reclamados"])
        for m in self.al.con.execute("SELECT * FROM mensajes WHERE chat_id=? AND procesado=0 AND enviado_utc>? ORDER BY enviado_utc, message_id", (chat, enviada)).fetchall():
            if m["message_id"] in propios or self.voz_pendiente(m):
                continue                                                   # una nota de voz sin transcribir se queda para la próxima vuelta
            if m["responde_a"] in d["bot_ids"] or (d["autor"]["id"] and m["usuario_id"] == d["autor"]["id"]):
                d["reclamados"].append(m["message_id"])
                d["en_ronda"].append(m["message_id"])
                self.al.marcar_procesados([m])                             # ya no es un reporte nuevo: es parte de esta conversación
                d["ultima_respuesta_utc"] = max(d.get("ultima_respuesta_utc") or "", m["recibido_utc"])
        if d["en_ronda"]:
            filas = [self.al.mensaje(chat, i) for i in d["en_ronda"]]
            fotos_pendientes = any(f["file_id"] and not f["foto"] and not (f["foto_error"] or "").startswith(("grande", "purgada")) for f in filas)
            callado = AL.iso(ahora - datetime.timedelta(seconds=QUIETUD_SEG))
            listo = d["ultima_respuesta_utc"] <= callado and not fotos_pendientes
            d["foto_en_ronda"] = any(f["adjunto"] == "photo" for f in filas)
            self.al.aclaracion_guardar(chat, conv["clave"], "respondida" if listo else "esperando", conv["ronda"], d, ahora)
            return
        espera = (ahora - GR._utc(enviada)).total_seconds() / 60
        if espera >= VENCE_MIN:
            d.setdefault("notas", []).append(f"El autor no respondió a la pregunta en {VENCE_MIN} minutos.")
            self.al.aclaracion_guardar(chat, conv["clave"], "vencida", conv["ronda"], d, ahora)
            log(f"Aclaración del reporte #{conv['clave']}: sin respuesta en {VENCE_MIN} min; se registra con lo que hay.")
            return
        if espera >= RECORDATORIO_MIN and not d.get("recordatorio"):
            sid = self.decir(chat, redactar_recordatorio({"turno": d["cierre"]["turno"], "fecha": d["cierre"]["fecha"]}), d["autor"], d["originales"][0])
            d["recordatorio"] = {"salida_id": sid}
            log(f"Aclaración del reporte #{conv['clave']}: recordatorio enviado.")
        self.al.aclaracion_guardar(chat, conv["clave"], "esperando", conv["ronda"], d, ahora)
