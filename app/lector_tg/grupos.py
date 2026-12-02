"""Reportes de cierre: agrupa los mensajes de un chat de cierres, decide de quién es cada reporte y su turno.

Un REPORTE es una racha de mensajes (fotos, textos, respuestas) donde ninguno llega a más de 1 minuto del anterior (TG_VENTANA_MIN). Una edición pertenece
al reporte de su mensaje original y no alarga el plazo. Un reporte nuevo empieza cuando pasan más de 1 minuto, o cuando aparece una marca
de otra persona. La marca es un mensaje (o pie de foto) que empieza con «J » o «R ».

Turno (solo M o V), por niveles; el primero que se pueda definir manda:
  1. (QA y producción) el NOMBRE escrito arriba de la libreta, junto al fondo («Jeremy 600» = M, «Rodolfo 600» = V; con dos nombres, el de arriba).
     Se aplica a cada cierre con su propia libreta (`Reglas.turno_libreta`, la usa lector_ia/proceso.py); las reglas siguientes son su respaldo:
  2. QA          marca J -> M, marca R -> V; si no hay marca: persona (nombre parecido a Jeremy o Rodolfo); si no, 3.
     Producción  la persona que lo manda (su turno está en la tabla de usuarios del tablero, pantalla Datos > Nómina; tolera «Jeremy Ruiz»,
                 «jeremmy»); si no, 3.
  3. QA          minutos 40 a 50 de la hora de llegada = V, el resto M.
     Producción  21:30 a 23:30 = V, cualquier otro horario M.
"""
import datetime
import difflib
import re
import sqlite3
import time
import unicodedata

from . import turnos as TU

VENTANA_SEG = 60           # 1 minuto (antes 5; con los lotes de varios cierres cada reporte se atiende en segundos). Para otro valor: TG_VENTANA_MIN
_MARCA = re.compile(r"\s*([JR])(?:\s|$)", re.I)


def marca(texto):
    """'J' o 'R' si el texto empieza con «J » o «R »; si no, None."""
    m = _MARCA.match(texto or "")
    return m.group(1).upper() if m else None


def _utc(texto):
    return datetime.datetime.strptime(texto, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)


def _norm(texto):
    sin = unicodedata.normalize("NFKD", texto or "")
    return "".join(c for c in sin if not unicodedata.combining(c)).strip().lstrip("@").casefold()


def agrupar(mensajes, ventana_seg=VENTANA_SEG):
    """Mensajes de UN chat (cualquier orden) -> lista de reportes {id, chat_id, mensajes, dueno}, del más viejo al más nuevo."""
    grupos, actual, ultimo = [], None, None
    for m in sorted(mensajes, key=lambda m: (m["enviado_utc"], m["message_id"])):
        t, letra = _utc(m["enviado_utc"]), marca(m["texto"])
        nuevo = (actual is None or (t - ultimo).total_seconds() > ventana_seg
                 or bool(letra and actual["dueno"] and letra != actual["dueno"]))
        if nuevo:
            actual = {"id": m["message_id"], "chat_id": m["chat_id"], "mensajes": [], "dueno": None}
            grupos.append(actual)
        if letra and actual["dueno"] is None:
            actual["dueno"] = letra          # también vale si la marca llega después de las fotos, dentro del plazo
        actual["mensajes"].append(m)
        ultimo = t
    return grupos


def leer_personal(texto):
    """'Jeremy=M;Rodolfo=V' -> {'jeremy': 'M', 'rodolfo': 'V'}"""
    personal = {}
    for parte in filter(None, (p.strip() for p in (texto or "").split(";"))):
        nombre, _, turno = parte.partition("=")
        if not nombre.strip() or turno.strip().upper() not in ("M", "V"):
            raise ValueError(f"TG_TURNOS_PERSONAL (opcional): no entiendo «{parte}» (usa Nombre=M;Otro=V)")
        personal[_norm(nombre)] = turno.strip().upper()
    return personal


def personal_desde_db(ruta_db):
    """Turno de cada persona según la tabla de usuarios del tablero (activos con turno M o V): {nombre normalizado: turno}. Cada persona entra con su
    usuario y con su nombre en Telegram. Vacío si la base no existe todavía o no tiene esas columnas (versión anterior)."""
    personal = {}
    try:
        con = sqlite3.connect(f"file:{ruta_db}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return personal
    try:
        for usuario, telegram, turno in con.execute('SELECT "user", nombre_telegram, turno FROM usuarios WHERE activo=1 AND turno IN (\'M\', \'V\')'):
            for nombre in (usuario, telegram):
                if nombre and _norm(nombre):
                    personal[_norm(nombre)] = turno
    except sqlite3.Error:
        pass
    finally:
        con.close()
    return personal


def turno_por_nombre(texto, personal):
    """Turno de un nombre escrito a mano o de Telegram, tolerando variantes («Jeremy Ruiz», «jeremmy», «@Rodolfo_gym»): alguna palabra del texto
    se parece (>= 80 %, misma inicial) al nombre de alguien de `personal`. None si no hay parecido o hay dos turnos distintos."""
    palabras = [p for p in re.split(r"[^a-z0-9]+", _norm(texto)) if len(p) >= 3]
    turnos = set()
    for palabra in palabras:
        for nombre, turno in personal.items():
            if palabra == nombre or (palabra[0] == nombre[0] and difflib.SequenceMatcher(None, palabra, nombre).ratio() >= 0.8):
                turnos.add(turno)
    return turnos.pop() if len(turnos) == 1 else None


class Reglas:
    def __init__(self, zona, qa=False, personal=None, ventana_seg=VENTANA_SEG, ruta_db=None, refrescar_seg=30):
        """`personal` = turnos fijos {nombre: turno} (opcional); `ruta_db` = la base del tablero, de donde salen (y se vuelven a leer cada
        `refrescar_seg` segundos) los turnos de la tabla de usuarios; lo que dice la tabla manda sobre `personal`."""
        self.zona, self.qa, self.ventana_seg = zona, qa, ventana_seg
        self._fijo, self._ruta_db, self._refrescar, self._leido = dict(personal or {}), ruta_db, refrescar_seg, None
        self._personal = dict(self._fijo)

    @property
    def personal(self):
        """El mismo diccionario siempre (quien lo guarde ve los cambios); se actualiza solo si cambió la tabla de usuarios."""
        if self._ruta_db and (self._leido is None or time.monotonic() - self._leido > self._refrescar):
            self._leido = time.monotonic()
            nuevo = dict(self._fijo)
            nuevo.update(personal_desde_db(self._ruta_db))
            self._personal.clear()
            self._personal.update(nuevo)
        return self._personal

    def turno_de_persona(self, m):
        """Turno fijo de quien mandó el mensaje, por nombre, nombre de pila, @usuario o id de Telegram. None si no está en la lista."""
        nombre = _norm(m["usuario"])
        for clave in (nombre, nombre.split(" ")[0] if nombre else "", _norm(m["username"]), str(m["usuario_id"] or "")):
            if clave and clave in self.personal:
                return self.personal[clave]
        return turno_por_nombre(f"{m['usuario'] or ''} {m['username'] or ''}", {k: v for k, v in self.personal.items() if not k.isdigit()})

    def turno_libreta(self, nombre):
        """Regla principal: el nombre escrito arriba de la libreta (Jeremy = M, Rodolfo = V, según la tabla de usuarios)."""
        return turno_por_nombre(nombre, {k: v for k, v in self.personal.items() if not k.isdigit()}) if nombre else None

    def turno(self, grupo):
        """(turno, origen) con origen = prefijo | persona | hora."""
        if self.qa and grupo["dueno"]:
            return ("M" if grupo["dueno"] == "J" else "V"), "prefijo"
        for m in grupo["mensajes"]:
            t = self.turno_de_persona(m)
            if t:
                return t, "persona"
        primero = _utc(grupo["mensajes"][0]["enviado_utc"]).astimezone(self.zona)
        return TU.turno_de_llegada(primero, self.qa), "hora"

    def describir(self, grupo):
        turno, origen = self.turno(grupo)
        ms = grupo["mensajes"]
        local = lambda m: _utc(m["enviado_utc"]).astimezone(self.zona).strftime("%H:%M:%S")
        dueno = grupo["dueno"] or "?"
        aviso = "" if grupo["dueno"] or not self.qa else "  (sin J/R: en QA el bot preguntaría de quién es)"
        return (f"{local(ms[0])}–{local(ms[-1])} reporte #{grupo['id']}: dueño {dueno} → turno {turno} ({origen}) · "
                f"{len(ms)} mensaje(s): {', '.join('#' + str(m['message_id']) for m in ms)}{aviso}")
