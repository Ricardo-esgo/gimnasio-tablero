"""Notas de voz: se transcriben con Whisper (faster-whisper), dentro de este mismo contenedor y sin mandar el audio a ningún servicio de fuera.

El receptor de Telegram ya descarga la nota (.ogg). Aquí se transcribe y el texto queda en el mensaje como si lo hubieran escrito; desde ese momento
cierres, aclaraciones y gastos lo tratan como cualquier texto. Mientras una nota no se transcribe, lo que depende de ella espera (no se marca como procesada).

  - Si no se entiende (vacía, ruido, poca seguridad) se le pide al autor que la escriba o la repita; esa nota no se usa.
  - Una nota que EMPIEZA con «gasto», «arroba gasto» o «registrar gasto» se toma como «@gasto» (el formulario de gastos por voz).
  - Si Whisper no está instalado o IA_VOZ=no, las notas se ignoran como antes y nada se queda esperando.

El modelo (IA_VOZ_MODELO, por omisión «base») se descarga la primera vez a DB_DIR/lector_ia/whisper y se conserva ahí.
"""
import math
import os
import re
import threading
import time

from lector_tg import almacen as AL

ADJUNTOS_DE_VOZ = ("voice", "audio")
CONFIANZA_MIN = 0.4                        # exp(promedio del logprob de Whisper): 0.4 ≈ lo mínimo que todavía suena a lo que se dijo
INTENTOS = 3                               # si Whisper falla tres veces con una nota, se le pide al autor que escriba
DIAS_ATRAS = 3
HABLADO = re.compile(r"^\W*(?:(?:arroba|@)[\s,.]*)?(?:registrar\s+(?:un\s+|el\s+)?)?gasto\b[\s,.:;\-]*", re.I)
SE_ENTENDIO_MAL = "no pude entender tu nota de voz. ¿Me la mandas otra vez o la escribes, por favor?"


def con_disparador(texto):
    """«Gasto, detalle.» -> «@gasto detalle.»: una nota de voz que empieza con la palabra gasto abre el formulario de gastos."""
    m = HABLADO.match(texto or "")
    return ("@gasto " + texto[m.end():]).strip() if m else texto


class Whisper:
    """faster-whisper en CPU (int8). Se carga la primera vez que se usa (o antes, con `precalentar`)."""

    def __init__(self, modelo="base", carpeta=None, idioma="es"):
        self.modelo, self.carpeta, self.idioma = modelo, carpeta, idioma or None
        self._m, self._candado, self.error = None, threading.Lock(), None

    @staticmethod
    def instalado():
        return Whisper.problema() is None

    @staticmethod
    def problema():
        """None si faster-whisper se puede usar; si no, el motivo real («ModuleNotFoundError: …» si no está, otro error si está pero no carga)."""
        try:
            import faster_whisper  # noqa: F401
            return None
        except Exception as e:                                    # ImportError, pero también fallos de librerías del sistema al cargar
            return f"{type(e).__name__}: {e}"

    def _cargar(self):
        with self._candado:
            if self._m is None:
                from faster_whisper import WhisperModel
                if self.carpeta:
                    os.makedirs(self.carpeta, exist_ok=True)
                self._m = WhisperModel(self.modelo, device="cpu", compute_type="int8", download_root=self.carpeta)
        return self._m

    def precalentar(self, log=print):
        """Carga (y, la primera vez, descarga) el modelo en segundo plano para que la primera nota no espere minutos."""
        def cargar():
            try:
                log(f"Voz: cargando el modelo de Whisper «{self.modelo}» (la primera vez se descarga; puede tardar unos minutos).")
                t = time.time()
                self._cargar()
                log(f"Voz: modelo listo en {time.time() - t:.0f} s.")
            except Exception as e:
                self.error = f"{type(e).__name__}: {e}"
                log(f"ERROR de voz: no se pudo cargar el modelo ({self.error}). Las notas de voz se piden por escrito.")
        threading.Thread(target=cargar, daemon=True).start()

    def listo(self):
        return self._m is not None

    def transcribir(self, ruta):
        """-> (texto, confianza 0-1). Confianza = exp(promedio del avg_logprob de los segmentos con voz)."""
        if self.error:
            raise RuntimeError(self.error)
        modelo = self._cargar()
        segmentos, _ = modelo.transcribe(ruta, language=self.idioma, beam_size=3, vad_filter=True, condition_on_previous_text=False)
        piezas, logprobs = [], []
        for s in segmentos:
            if s.no_speech_prob is not None and s.no_speech_prob > 0.8:
                continue                                                  # ruido o silencio
            piezas.append(s.text.strip())
            logprobs.append(s.avg_logprob)
        texto = " ".join(p for p in piezas if p).strip()
        return texto, (math.exp(sum(logprobs) / len(logprobs)) if logprobs else 0.0)


class Voz:
    """El paso de la lectura que convierte las notas de voz en texto. `motor.transcribir(ruta) -> (texto, confianza)`."""

    def __init__(self, vivo, motor, confianza_min=CONFIANZA_MIN):
        self.v, self.al, self.motor, self.confianza_min = vivo, vivo.al, motor, confianza_min
        self.activa = motor is not None
        self._fallos = {}

    def pendiente(self, m):
        """True si el mensaje es una nota de voz con el audio ya descargado (o por descargarse) que aún no se transcribe: lo que dependa de ella espera."""
        return (self.activa and m["adjunto"] in ADJUNTOS_DE_VOZ and m["transcripcion"] is None
                and not (m["foto_error"] or "").startswith(("grande", "purgada")))

    def ciclo(self, ahora, limite=2):
        """Transcribe las notas de voz pendientes (de la más vieja a la más nueva). Regresa cuántas atendió."""
        if not self.activa:
            return 0
        desde = AL.iso(ahora - __import__("datetime").timedelta(days=DIAS_ATRAS))
        notas = self.al.con.execute("SELECT * FROM mensajes WHERE adjunto IN ('voice','audio') AND foto IS NOT NULL AND transcripcion IS NULL AND enviado_utc>=? "
                                    "ORDER BY enviado_utc, message_id LIMIT ?", (desde, limite)).fetchall()
        for m in notas:
            clave = (m["chat_id"], m["message_id"])
            try:
                texto, confianza = self.motor.transcribir(self.al.ruta_foto(m["foto"]))
            except Exception as e:
                self._fallos[clave] = self._fallos.get(clave, 0) + 1
                self.v_log(f"ERROR al transcribir la nota #{m['message_id']} ({type(e).__name__}: {e}); intento {self._fallos[clave]} de {INTENTOS}.")
                if self._fallos[clave] < INTENTOS:
                    continue
                texto, confianza = "", 0.0
                self.v.avisar(f"No pude transcribir una nota de voz de {m['usuario'] or '?'} (mensaje #{m['message_id']}): {type(e).__name__}.")
            if texto and confianza >= self.confianza_min:
                hablado = con_disparador(texto)
                self.al.guardar_transcripcion(m["chat_id"], m["message_id"], texto, f"{m['texto']} {hablado}".strip() if m["texto"] else hablado)
                self.v_log(f"Nota de voz #{m['message_id']} de {m['usuario'] or '?'} transcrita (seguridad {confianza:.2f}): «{texto[:80]}»")
            else:
                self.al.guardar_transcripcion(m["chat_id"], m["message_id"], "", None)
                nombre = (m["usuario"] or "").split()
                self.v.decir(m["chat_id"], SE_ENTENDIO_MAL, {"id": m["usuario_id"], "nombre": nombre[0] if nombre else "", "username": m["username"]}, m["message_id"])
                self.v_log(f"Nota de voz #{m['message_id']} de {m['usuario'] or '?'}: no se entendió (seguridad {confianza:.2f}); se le pidió al autor que la escriba.")
        return len(notas)

    def v_log(self, msg):
        from .vivo import log
        log(msg)
