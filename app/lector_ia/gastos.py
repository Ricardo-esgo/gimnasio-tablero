"""Gastos con el bot de Telegram. Tres caminos, todos sin esperas: el bot responde en cuanto llega el mensaje.

  1. FOTO de un ticket en el chat de operaciones (las fotos del chat de cierres solo se leen como cierres; una imagen de otro tema se ignora): Claude lee fecha, tienda, total y forma de pago
     y propone tipo y concepto con lo que ya hay en la base. Se registra de una vez si todo está claro; si no, el bot pregunta SOLO lo que falte
     (monto, tipo, concepto). Sin fecha en el ticket se usa la del mensaje; sin forma de pago, efectivo.
  2. «@gasto» o «@registrar gasto» (solo): formulario corto. Tipo Insumos, efectivo, fecha del mensaje; botones para el concepto («2 x agua», «1 x agua», «papel de baño», «Otro»)
     y el autor escribe el monto. Estado verde.
  3. «@gasto detalle»: tipo con botones (los de la base), concepto escrito, forma de pago con botones (efectivo, tarjeta, transferencia) y monto escrito.
     Estado verde. (Cualquier otro texto después de «@gasto», como «@gasto 350 zorro efectivo», lo interpreta Claude y se pregunta lo que falte.)

Los botones salen bajo el mensaje del bot y solo valen para quien mandó el gasto (también se puede contestar escribiendo). Las preguntas se hacen respondiendo
al mensaje del autor y mencionándolo. El gasto queda a nombre de quien lo mandó. Plazos (igual que las aclaraciones de los cierres): recordatorio a los 20 min;
a los 40 min sin respuesta se registra con lo que hay, en amarillo y con la nota de lo que faltó (sin monto no se puede registrar: se avisa en operaciones).
Las opciones salen de los valores que ya hay en la tabla de gastos (GET /api/v1/catalogos) más los tipos base.
"""
import datetime
import difflib
import json
import os
import re
import unicodedata

from lector_tg import almacen as AL
from lector_tg import grupos as GR

from .api_kpis import ErrorRed
from .ejecutor import ErrorLectura

DISPARADOR = re.compile(r"^\s*[@/][\"“”']?(?:registrar\s+(?:un\s+|el\s+)?)?gasto[\"“”']?(?![\w])(?:@\w+)?[\s:,.\-]*(.*)$", re.I | re.S)
TIPOS_BASE = ("Insumos", "Mercancía", "Nómina", "Renta", "Servicios", "Expansión")
ORDENES = {"rapido": ("concepto", "monto"), "detalle": ("tipo", "concepto", "pago", "monto"),
           "foto": ("monto", "tipo", "concepto"), "libre": ("monto", "tipo", "concepto")}      # qué se pregunta en cada camino, en este orden
RAPIDOS = ("2 x agua", "1 x agua", "papel de baño")           # botones de «@gasto» (cambian con GASTO_RAPIDOS)
OTRO = "Otro"
RECORDATORIO_MIN = 20
VENCE_MIN = 40
QUIETUD_SEG = 0                   # el bot contesta en cuanto llega el mensaje (antes esperaba unos segundos por si venía editado o en dos partes)
MAX_OPCIONES = 8
DIAS_ATRAS = 90                   # una fecha más vieja que esto se pregunta de nuevo
VUELTAS_CATALOGO_SEG = 600
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre")
REINTENTOS = (60, 300, 900)


def _norm(t):
    t = unicodedata.normalize("NFKD", str(t or ""))
    return re.sub(r"\s+", " ", "".join(c for c in t if not unicodedata.combining(c))).strip().lower()


def dinero(x):
    return f"${x:,.0f}" if abs(x - round(x)) < 0.005 else f"${x:,.2f}"


def fecha_humana(f):
    f = datetime.date.fromisoformat(str(f))
    return f"{f.day} de {MESES[f.month - 1]}"


# ---------------------------------------------------------------- lectura de lo que escribe el autor
def parse_monto(texto):
    m = re.search(r"\$?\s*(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?", texto or "")
    if not m:
        return None
    v = float(m.group(1).replace(",", "") + ("." + m.group(2) if m.group(2) else ""))
    return v if v > 0 else None


def parse_pago(texto):
    t = _norm(texto)
    if re.search(r"efectiv|cash|contado", t):
        return "efectivo"
    if re.search(r"tarjeta|transfer|spei|electr|debito|credito|terminal|mercado ?pago|deposito|clip", t):
        return "electronico"
    return None


def parse_fecha(texto, hoy):
    """Fecha (datetime.date) que dice el texto: hoy, ayer, antier, AAAA-MM-DD, 3/11, 3-11-2026, «3 de noviembre». None si no se entiende o es futura / muy vieja."""
    t = _norm(texto)
    f = None
    try:
        if re.search(r"\bhoy\b", t):
            f = hoy
        elif re.search(r"\bantier\b|\banteayer\b|\bantes de ayer\b", t):
            f = hoy - datetime.timedelta(days=2)
        elif re.search(r"\bayer\b", t):
            f = hoy - datetime.timedelta(days=1)
        elif (m := re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)):
            f = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        elif (m := re.search(r"\b(\d{1,2})\s*(?:de\s+)?(" + "|".join(x[:3] for x in MESES) + r")[a-z]*(?:\s+(?:de\s+)?(\d{4}))?", t)):
            mes = [x[:3] for x in MESES].index(m.group(2)) + 1
            f = datetime.date(int(m.group(3) or hoy.year), mes, int(m.group(1)))
        elif (m := re.search(r"\b(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?\b", t)):
            a = int(m.group(3)) if m.group(3) else hoy.year
            f = datetime.date(a + 2000 if a < 100 else a, int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None
    if f is None:
        return None
    if f > hoy and not re.search(r"\d{4}", t):
        try:
            f = f.replace(year=f.year - 1)                  # «30/12» dicho en enero es del año pasado
        except ValueError:
            return None
    return f if hoy - datetime.timedelta(days=DIAS_ATRAS) <= f <= hoy else None


def elegir_opcion(texto, opciones):
    """El número de la opción o su texto (aproximado) -> la opción; None si no coincide."""
    t = (texto or "").strip()
    m = re.fullmatch(r"\D{0,3}(\d{1,2})\D{0,2}", t)
    if m:
        n = int(m.group(1))
        return opciones[n - 1] if 1 <= n <= len(opciones) else None
    n = _norm(t)
    if not n:
        return None
    for o in opciones:
        if _norm(o) == n:
            return o
    for o in opciones:
        if _norm(o).startswith(n) or (len(n) >= 4 and n.startswith(_norm(o))):
            return o
    cerca = difflib.get_close_matches(n, [_norm(o) for o in opciones], n=1, cutoff=0.8)
    return next((o for o in opciones if _norm(o) == cerca[0]), None) if cerca else None


# ---------------------------------------------------------------- lo que se le pide a Claude
def _catalogo_texto(cat):
    lineas = []
    for t in cat["tipos"]:
        ej = cat["conceptos"].get(t) or []
        lineas.append(f"- {t}" + (": ejemplos de conceptos que ya se usan: " + "; ".join(f"«{c}»" for c in ej[:5]) if ej else ""))
    return "\n".join(lineas)


FORMA = """{"es_gasto": true, "tienda": "nombre del negocio o null", "fecha": "AAAA-MM-DD o null", "total": 0, "articulos": ["lo que se compró, corto"],
 "forma_pago": "efectivo|tarjeta|transferencia|null", "tipo": "uno de los tipos permitidos o null", "concepto": "texto corto o null",
 "seguridad": "alta|media|baja", "dudas": ["lo que no se lee o no es seguro"]}"""

REGLAS = """Tipos permitidos (en «tipo» usa EXACTAMENTE uno, tal cual):
{tipos}
Cómo clasificar: «Mercancía» = productos que el gimnasio compra para revender (bebidas, barras, suplementos, botanas; p. ej. las compras en Aurrerá o en Zorro de
esos productos); «Insumos» = material de uso del gimnasio (limpieza, papelería, refacciones menores); «Servicios» = luz, agua, internet, teléfono, mantenimiento;
«Renta», «Nómina»; «Expansión» = equipo, mobiliario u obras. Si dudas entre dos, elige la más probable y baja la «seguridad».
«concepto»: corto, en minúsculas, con el estilo de los ejemplos y con la tienda cuando ayude («compras mercancías Aurrerá»).
«forma_pago»: efectivo, tarjeta (ticket de terminal, voucher) o transferencia (SPEI); si no se ve, null. «total»: el monto pagado, con centavos si los tiene.
«seguridad»: alta = total, tipo y concepto claros; media = tipo o concepto razonables pero no seguros; baja = no se sabe en qué se gastó o no se lee el total.
No inventes: lo que no se vea ni se diga va en null. Responde SOLO con un objeto JSON, sin texto antes ni después, con esta forma:
"""


def prompt_ticket(cat, hoy, texto):
    return ("Eres el lector de gastos de un gimnasio. Recibes la foto de UN ticket, nota o comprobante de pago y, si lo hay, el texto que escribió quien la mandó.\n"
            f"Hoy es {hoy.isoformat()}. Transcribe lo que se ve y propón la clasificación.\n"
            "Si la imagen NO es un ticket, nota o comprobante de un gasto (una selfie, un cierre de caja, un meme…), responde {\"es_gasto\": false}.\n\n"
            + REGLAS.format(tipos=_catalogo_texto(cat)) + FORMA + f"\n\nTEXTO QUE ESCRIBIÓ QUIEN LA MANDÓ: {texto.strip() or '(ninguno)'}")


def prompt_texto(cat, hoy, texto):
    return ("Eres el asistente de gastos de un gimnasio. Una persona avisa un gasto por mensaje de texto. Extrae lo que diga, sin inventar.\n"
            f"Hoy es {hoy.isoformat()} (calcula «ayer», «antier» o «el lunes» respecto a hoy).\n\n"
            + REGLAS.format(tipos=_catalogo_texto(cat)) + FORMA + f"\n\nMENSAJE: {texto.strip()}")


def validar_lectura(crudo, tipos, hoy):
    """Lo que dijo Claude -> campos normalizados (None lo que no se sabe). Nunca falla: un formato raro solo deja los campos vacíos."""
    crudo = crudo if isinstance(crudo, dict) else {}
    r = {"es_gasto": crudo.get("es_gasto") is not False, "tienda": None, "fecha": None, "monto": None, "pago": None, "tipo": None, "concepto": None,
         "articulos": [], "seguridad": "baja", "dudas": []}
    if not r["es_gasto"]:
        return r
    r["tienda"] = str(crudo.get("tienda") or "").strip()[:60] or None
    try:
        f = datetime.date.fromisoformat(str(crudo.get("fecha")))
        r["fecha"] = f if hoy - datetime.timedelta(days=DIAS_ATRAS) <= f <= hoy else None
    except ValueError:
        pass
    total = crudo.get("total")
    try:
        total = float(re.sub(r"[\s$,]", "", total)) if isinstance(total, str) else float(total) if total is not None else None
    except ValueError:
        total = None
    r["monto"] = round(total, 2) if total and total > 0 else None
    forma = _norm(crudo.get("forma_pago"))
    r["pago"] = "efectivo" if forma == "efectivo" else "electronico" if forma in ("tarjeta", "transferencia", "electronico") else None
    r["tipo"] = elegir_opcion(str(crudo.get("tipo") or ""), list(tipos)) if crudo.get("tipo") else None
    r["concepto"] = " ".join(str(crudo.get("concepto") or "").split())[:200] or None
    r["articulos"] = [str(a)[:60] for a in (crudo.get("articulos") or []) if a][:12]
    r["seguridad"] = crudo.get("seguridad") if crudo.get("seguridad") in ("alta", "media", "baja") else "baja"
    r["dudas"] = [" ".join(str(d).split())[:200] for d in (crudo.get("dudas") or []) if d][:3]
    return r


# ---------------------------------------------------------------- el motor
class Gastos:
    def __init__(self, vivo):
        self.v = vivo
        self.al, self.chats, self.reglas, self.ejecutor, self.api = vivo.al, vivo.chats, vivo.reglas, vivo.ejecutor, vivo.api
        self._cat = None, None
        self.pool, self._lecturas = None, {}                    # con `pool` (hilos) las lecturas con Claude no detienen al resto; sin él se hacen en el momento
        self.rapidos = tuple(getattr(vivo, "gasto_rapidos", None) or RAPIDOS)

    # ----- catálogo
    def catalogo(self, ahora):
        guardado, cuando = self._cat
        if guardado and (ahora - cuando).total_seconds() < VUELTAS_CATALOGO_SEG:
            return guardado
        api = {}
        if self.api is not None and hasattr(self.api, "catalogos"):
            try:
                api = self.api.catalogos() or {}
            except ErrorRed:
                if guardado:                                       # el tablero no contestó: se sigue con lo que ya se tenía y se vuelve a intentar en un minuto
                    self._cat = (guardado, ahora - datetime.timedelta(seconds=VUELTAS_CATALOGO_SEG - 60))
                    return guardado
                api = {}
        tipos = []
        for t in list(api.get("tipos") or []) + list(TIPOS_BASE):
            if _norm(t) not in {_norm(x) for x in tipos}:
                tipos.append(t)
        conceptos = {_norm(k): list(v) for k, v in (api.get("conceptos") or {}).items()}
        cat = {"tipos": tipos, "conceptos": {t: conceptos.get(_norm(t), []) for t in tipos}}
        self._cat = (cat, ahora)
        return cat

    def _hoy(self, ahora):
        return ahora.astimezone(self.reglas.zona).date()

    # ----- lo que consulta el ciclo de cierres
    def es_pendiente(self, m):
        f = self.al.error_info(m["chat_id"], m["message_id"])
        return bool(f and f["tipo"] == "gasto")

    # ----- arranque de conversaciones
    def ciclo(self, ahora):
        self.avanzar(ahora)
        self.iniciar(ahora)
        self.registrar_listos(ahora)

    def iniciar(self, ahora):
        desde = AL.iso(ahora - datetime.timedelta(days=3))
        corte = AL.iso(ahora - datetime.timedelta(seconds=QUIETUD_SEG))
        for chat_id, c in self.chats.items():
            if "gasto" not in c["tipos"]:
                continue
            solo_gasto = "cierre" not in c["tipos"]
            for m in self.al.con.execute("SELECT * FROM mensajes WHERE chat_id=? AND procesado=0 AND enviado_utc>=? ORDER BY enviado_utc, message_id", (chat_id, desde)).fetchall():
                disp = DISPARADOR.match(m["texto"] or "")
                es_foto = m["adjunto"] == "photo"
                if es_foto and not solo_gasto:                                     # en el chat de cierres toda foto es de un cierre; un gasto va en operaciones
                    if disp:
                        self._redirigir(chat_id, m, ahora)
                    continue
                if not (disp or (es_foto and solo_gasto)) or self.v.voz_pendiente(m):
                    continue
                if max(m["recibido_utc"], m["editado_utc"] or "") > corte:
                    continue
                if es_foto and m["file_id"] and not m["foto"] and not (m["foto_error"] or "").startswith(("grande", "purgada")):
                    continue                                                       # la foto aún no se descarga
                if self.al.aclaracion(chat_id, f"g{m['message_id']}"):
                    self.al.marcar_procesados([m])
                    continue
                fila = self.al.error_info(chat_id, m["message_id"])
                if fila and (fila["estado"] == "error" or (fila["siguiente_utc"] and fila["siguiente_utc"] > AL.iso(ahora))):
                    continue
                try:
                    self._arrancar(c, m, disp, ahora)
                except Exception as e:                                             # un gasto con problemas no detiene a los demás
                    self.v_log(f"ERROR inesperado con el gasto #{m['message_id']}: {type(e).__name__}: {e}")
                    self._fallo_lectura(m, ahora, f"{type(e).__name__}: {e}")

    def _redirigir(self, chat_id, m, ahora):
        """Alguien mandó la foto de un gasto al chat de cierres: se le avisa una vez y esa foto no se lee como cierre."""
        if self.al.aclaracion(chat_id, f"g{m['message_id']}"):
            return
        nombre = (m["usuario"] or "").split()
        autor = {"id": m["usuario_id"], "nombre": nombre[0] if nombre else "", "username": m["username"]}
        self.v.decir(chat_id, "las fotos de gastos se mandan al chat de operaciones; aquí solo se leen los cierres. Mándala allá, por favor.", autor, m["message_id"])
        self.al.aclaracion_guardar(chat_id, f"g{m['message_id']}", "cerrada", 0, {"redirigido": True}, ahora)
        self.al.marcar_procesados([m])
        self.v_log(f"Foto #{m['message_id']} con «@gasto» en el chat de cierres: se pidió mandarla a operaciones.")

    def v_log(self, msg):
        from .vivo import log
        log(msg)

    def _fallo_lectura(self, m, ahora, motivo):
        previo = self.al.error_info(m["chat_id"], m["message_id"])
        intentos = (previo["intentos"] if previo else 0) + 1
        nombre = (m["usuario"] or "").split()
        datos = dict(tipo="gasto", personal=nombre[0] if nombre else "", total=None, fecha=GR._utc(m["enviado_utc"]).astimezone(self.reglas.zona).date().isoformat())
        if intentos > len(REINTENTOS):
            self.al.marcar_error(m["chat_id"], m["message_id"], motivo)
            self.al.marcar_procesados([m])
            self.al.error_anotar(m["chat_id"], m["message_id"], estado="error", intentos=intentos, motivo=motivo, ahora=ahora, **datos)
            self.v.avisar(f"No pude leer el gasto de {m['usuario'] or '?'} (mensaje #{m['message_id']}): {motivo}. Un administrador puede reenviarlo desde Revisión "
                          "(opción «error tablero») o capturarlo a mano.")
            return
        self.al.error_anotar(m["chat_id"], m["message_id"], estado="reintentando", intentos=intentos, motivo=motivo, ahora=ahora,
                             siguiente=AL.iso(ahora + datetime.timedelta(seconds=REINTENTOS[intentos - 1])), **datos)
        self.v_log(f"Gasto #{m['message_id']}: {motivo}; reintento en {REINTENTOS[intentos - 1]} s (intento {intentos}).")

    def _consulta(self, m, modo, resto, disp, cat, hoy):
        """Lo que se le pregunta a Claude por un gasto (foto o texto libre) -> respuesta cruda. No toca la base: puede correr en otro hilo."""
        if m["adjunto"] == "photo":
            if not hasattr(self.ejecutor, "preguntar"):
                raise ErrorLectura("este lector no puede leer tickets")
            return self.ejecutor.preguntar(prompt_ticket(cat, hoy, (disp.group(1) if disp else m["texto"]) or ""),
                                           [(os.path.basename(m["foto"]), self.al.ruta_foto(m["foto"]))])
        return self.ejecutor.preguntar(prompt_texto(cat, hoy, resto)) if hasattr(self.ejecutor, "preguntar") else {}

    def _arrancar(self, c, m, disp, ahora):
        cat, hoy = self.catalogo(ahora), self._hoy(ahora)
        lec = None
        resto = (disp.group(1) if disp else "").strip() if m["adjunto"] != "photo" else ""
        modo = "foto" if m["adjunto"] == "photo" else "rapido" if not resto else "detalle" if _norm(resto) in ("detalle", "detalles") else "libre"
        if modo == "foto" and not m["foto"]:
            self.al.marcar_procesados([m])
            self.v_log(f"Gasto #{m['message_id']}: la foto no está disponible ({m['foto_error']}); se ignora.")
            return
        try:
            if modo in ("rapido", "detalle"):
                lec = validar_lectura({}, cat["tipos"], hoy)                       # el formulario no necesita a Claude: las preguntas salen al instante
            else:
                clave = (m["chat_id"], m["message_id"])
                if self.pool is None:
                    crudo = self._consulta(m, modo, resto, disp, cat, hoy)
                else:                                                              # con Claude de por medio: se lee aparte para no frenar las demás conversaciones
                    f = self._lecturas.get(clave)
                    if f is None:
                        self._lecturas[clave] = self.pool.submit(self._consulta, m, modo, resto, disp, cat, hoy)
                        return
                    if not f.done():
                        return
                    del self._lecturas[clave]
                    crudo = f.result()
                lec = validar_lectura(crudo, cat["tipos"], hoy)
        except ErrorLectura as e:
            self._fallo_lectura(m, ahora, str(e) or "Claude no respondió")
            return
        if not lec["es_gasto"]:
            self.al.marcar_procesados([m])
            self.al.error_quitar(m["chat_id"], m["message_id"])
            self.v_log(f"Foto #{m['message_id']} del grupo de gastos: no es un ticket; se ignora.")
            return
        nombre = (m["usuario"] or "").split()
        fecha_msg = GR._utc(m["enviado_utc"]).astimezone(self.reglas.zona).date().isoformat()
        d = {"tipo_conv": "gasto", "modo": modo, "chat_id": m["chat_id"], "origen": m["message_id"],
             "autor": {"id": m["usuario_id"], "nombre": nombre[0] if nombre else "", "username": m["username"]},
             "foto": os.path.basename(m["foto"]) if m["foto"] else None, "tienda": lec["tienda"], "articulos": lec["articulos"],
             "campos": {"monto": lec["monto"], "tipo": lec["tipo"], "concepto": lec["concepto"], "pago": lec["pago"], "fecha": str(lec["fecha"]) if lec["fecha"] else None},
             "sugeridos": {}, "notas": list(lec["dudas"]), "seguridad": lec["seguridad"], "paso": None, "opciones": [], "intentos": 0, "defectos": [],
             "pregunta": None, "recordatorio": None, "bot_ids": [], "reclamados": [], "en_ronda": [], "ultima_respuesta_utc": None, "fecha_msg": fecha_msg,
             "dudoso": bool(lec["dudas"])}
        if modo in ("rapido", "detalle"):                                          # fecha del mensaje; en «@gasto» solo: tipo Insumos y efectivo
            d["campos"]["fecha"] = fecha_msg
            if modo == "rapido":
                d["campos"]["tipo"] = next((t for t in cat["tipos"] if _norm(t) == "insumos"), "Insumos")
                d["campos"]["pago"] = "efectivo"
        elif not d["campos"]["fecha"]:
            d["campos"]["fecha"] = fecha_msg
            d["notas"].append("La fecha no se vio; se usó el día del mensaje.")
        if modo in ("foto", "libre") and not d["campos"]["pago"]:
            d["campos"]["pago"] = "efectivo"
            d["notas"].append("No se indicó la forma de pago; se registró como efectivo.")
        if m["adjunto"] == "photo" and lec["seguridad"] == "baja":                  # Claude no está seguro: lo propuesto pasa a ser solo una sugerencia
            d["sugeridos"] = {"tipo": d["campos"]["tipo"], "concepto": d["campos"]["concepto"]}
            d["campos"]["tipo"] = d["campos"]["concepto"] = None
        elif m["adjunto"] == "photo" and (lec["seguridad"] == "media" or lec["dudas"]):
            d["notas"].append("El tipo y el concepto los propuso la lectura del ticket; conviene revisarlos.")
        self.al.marcar_procesados([m])
        self.al.error_quitar(m["chat_id"], m["message_id"])
        self._siguiente(d, m, ahora, intro=self._intro(d, lec))

    def _intro(self, d, lec):
        partes = []
        if d["foto"]:
            partes.append("vi el ticket" + (f" de {lec['tienda']}" if lec["tienda"] else ""))
        c = d["campos"]
        if c["monto"]:
            partes.append(f"por {dinero(c['monto'])}")
        if c["tipo"] and c["concepto"]:
            partes.append(f"({c['tipo']}: {c['concepto']})")
        return (" ".join(partes) + ". ") if partes else ""

    # ----- preguntas
    def _faltantes(self, d):
        c = d["campos"]
        return [k for k in ORDENES[d.get("modo") or "libre"] if not c.get(k)]

    def _opciones_concepto(self, d):
        cat = self.catalogo(self.v.reloj())
        tipo = d["campos"].get("tipo")
        ops = [d["sugeridos"]["concepto"]] if (d.get("sugeridos") or {}).get("concepto") else []
        for t, lista in cat["conceptos"].items():
            if tipo and _norm(t) == _norm(tipo):
                ops += [x for x in lista if _norm(x) not in {_norm(o) for o in ops}]
        return ops[:5]

    def _filas(self, d, paso, etiquetas, por_fila=2):
        botones = [[e, f"g{d['origen']}:{paso}:{i}"] for i, e in enumerate(etiquetas)]
        return [botones[i:i + por_fila] for i in range(0, len(botones), por_fila)]

    def _pregunta(self, d, paso, ahora, reintento=False):
        """-> (texto, botones|None). Con botones las opciones salen bajo el mensaje; sin ellos, numeradas en el texto. En los dos casos se puede contestar escribiendo."""
        cat, hoy = self.catalogo(ahora), self._hoy(ahora)
        ops, botones, usar = [], None, getattr(self.v, "botones", True)

        def con_opciones(pregunta, final):
            nonlocal botones
            if usar:
                botones = self._filas(d, paso, ops)
                return pregunta + final
            return pregunta + "\n" + "\n".join(f"{i}) {o}" for i, o in enumerate(ops, 1)) + "\nResponde con el número (o escríbelo)."
        if paso == "monto":
            texto = "¿de cuánto fue el gasto? Escribe solo el monto, por ejemplo 350 o 1,250.50."
        elif paso == "tipo":
            sug = (d.get("sugeridos") or {}).get("tipo")
            ops = (([sug] if sug else []) + [t for t in cat["tipos"] if t != sug])[:MAX_OPCIONES]
            texto = con_opciones("¿de qué tipo es el gasto?" + (f" Me parece que es «{sug}»." if sug else ""), " Elige uno.")
        elif paso == "concepto":
            if d.get("concepto_libre") or d.get("modo") == "detalle":
                ops = []
            elif d.get("modo") == "rapido":
                ops = list(self.rapidos) + [OTRO]
            else:
                ops = self._opciones_concepto(d)
            if ops:
                texto = con_opciones("¿qué fue el gasto?" if d.get("modo") == "rapido" else "¿cuál es el concepto del gasto?",
                                     " Elige una opción" + ("." if d.get("modo") == "rapido" else " o escríbelo con tus palabras."))
            else:
                texto = "¿cuál es el concepto del gasto? Escríbelo corto, por ejemplo: compras de limpieza."
        elif paso == "pago":
            ops = ["Efectivo", "Tarjeta", "Transferencia"]
            texto = con_opciones("¿cómo se pagó?", " Elige una opción.")
        else:
            ops = [f"Hoy ({fecha_humana(hoy)})", f"Ayer ({fecha_humana(hoy - datetime.timedelta(days=1))})"]
            texto = f"¿de qué fecha es el gasto?\n1) {ops[0]}\n2) {ops[1]}\nO escribe la fecha (por ejemplo 25/11)."
        d["paso"], d["opciones"] = paso, ops
        return ("no te entendí. " if reintento else "") + texto, botones

    def _siguiente(self, d, m, ahora, intro="", reintento=False):
        """Pregunta lo que falta; si ya está todo, deja el gasto listo para registrar."""
        falta = [] if d.get("abandonado") else self._faltantes(d)
        if not falta:
            d["paso"] = None
            self.al.aclaracion_guardar(d["chat_id"], f"g{d['origen']}", "listo", 0, d, ahora)
            return
        paso = d["paso"] if reintento else falta[0]
        texto, botones = self._pregunta(d, paso, ahora, reintento)
        if not reintento:
            d["intentos"] = 0
        d["pregunta"] = {"salida_id": self.v.decir(d["chat_id"], intro + texto, d["autor"], d["origen"], botones)}
        d["recordatorio"], d["en_ronda"] = None, []
        self.al.aclaracion_guardar(d["chat_id"], f"g{d['origen']}", "esperando", 0, d, ahora)

    # ----- respuestas, plazos
    def avanzar(self, ahora):
        for conv in self.al.aclaraciones_esperando(gasto=True):
            try:
                self._avanzar_una(conv, ahora)
            except Exception as e:
                self.v_log(f"ERROR en un gasto ({type(e).__name__}: {e}); se registra con lo que hay.")
                conv["datos"]["notas"].append("No se pudo completar la conversación con el autor.")
                conv["datos"]["vencida"] = True
                self.al.aclaracion_guardar(conv["chat_id"], conv["clave"], "listo", 0, conv["datos"], ahora)

    def _fila_origen(self, d):
        return self.al.mensaje(d["chat_id"], d["origen"])

    def _avanzar_una(self, conv, ahora):
        d, chat = conv["datos"], conv["chat_id"]
        s = self.al.salida(d["pregunta"]["salida_id"])
        if s is None or s["error"]:
            d["notas"].append("No se pudo enviar la pregunta al autor.")
            d["vencida"] = True
            self.al.aclaracion_guardar(chat, conv["clave"], "listo", 0, d, ahora)
            return
        if not s["enviado_utc"]:
            return
        for k in ("pregunta", "recordatorio"):
            if d.get(k):
                x = self.al.salida(d[k]["salida_id"])
                if x and x["message_id_enviado"] and x["message_id_enviado"] not in d["bot_ids"]:
                    d["bot_ids"].append(x["message_id_enviado"])
        actuales = [x["message_id_enviado"] for k in ("pregunta", "recordatorio") if d.get(k)
                    for x in [self.al.salida(d[k]["salida_id"])] if x and x["message_id_enviado"]]
        for p in self.al.pulsaciones_nuevas(chat, actuales):                    # un botón se atiende al instante
            self.al.marcar_pulsacion(p["id"])
            _, paso, i = (p["dato"].split(":") + ["", "", ""])[:3]
            if paso == d["paso"] and i.isdigit() and int(i) < len(d["opciones"]) and (not d["autor"]["id"] or p["usuario_id"] == d["autor"]["id"]):
                self._responder(conv, ahora, d["opciones"][int(i)])
                return
        propios = {d["origen"], *d["reclamados"]}
        for m in self.al.con.execute("SELECT * FROM mensajes WHERE chat_id=? AND procesado=0 AND enviado_utc>? ORDER BY enviado_utc, message_id", (chat, s["enviado_utc"])).fetchall():
            if m["message_id"] in propios or DISPARADOR.match(m["texto"] or "") or self.v.voz_pendiente(m):
                continue
            if m["responde_a"] in d["bot_ids"] or (d["autor"]["id"] and m["usuario_id"] == d["autor"]["id"] and m["adjunto"] in (None, "", "voice", "audio") and (m["texto"] or "").strip()):
                d["reclamados"].append(m["message_id"])
                d["en_ronda"].append(m["message_id"])
                self.al.marcar_procesados([m])
                d["ultima_respuesta_utc"] = max(d["ultima_respuesta_utc"] or "", m["recibido_utc"])
        if d["en_ronda"]:
            if d["ultima_respuesta_utc"] <= AL.iso(ahora - datetime.timedelta(seconds=QUIETUD_SEG)):
                self._responder(conv, ahora)
            else:
                self.al.aclaracion_guardar(chat, conv["clave"], "esperando", 0, d, ahora)
            return
        espera = (ahora - GR._utc(s["enviado_utc"])).total_seconds() / 60
        if espera >= VENCE_MIN:
            d["notas"].append(f"El autor no respondió a la pregunta en {VENCE_MIN} minutos.")
            d["vencida"] = True
            self.al.aclaracion_guardar(chat, conv["clave"], "listo", 0, d, ahora)
            self.v_log(f"Gasto #{d['origen']}: sin respuesta en {VENCE_MIN} min; se registra con lo que hay.")
            return
        if espera >= RECORDATORIO_MIN and not d.get("recordatorio"):
            d["recordatorio"] = {"salida_id": self.v.decir(chat, f"sigo esperando tu respuesta sobre el gasto{' de ' + d['tienda'] if d.get('tienda') else ''}. ¿Me ayudas, por favor?",
                                                           d["autor"], d["origen"])}
        self.al.aclaracion_guardar(chat, conv["clave"], "esperando", 0, d, ahora)

    def _responder(self, conv, ahora, texto=None):
        d, chat = conv["datos"], conv["chat_id"]
        if texto is None:
            textos = [t for t in ((self.al.mensaje(chat, i) or {"texto": ""})["texto"] for i in d["en_ronda"]) if (t or "").strip()]
            texto = textos[-1].strip() if textos else ""
        m = self._fila_origen(d)
        paso, c = d["paso"], d["campos"]
        ok = self._aplicar(d, paso, texto, ahora)
        if not ok:
            d["intentos"] += 1
            if d["intentos"] < 2:
                self._siguiente(d, m, ahora, reintento=True)
                return
            self._rendirse(d, paso, texto, ahora)
        self._siguiente(d, m, ahora)

    def _aplicar(self, d, paso, texto, ahora):
        c, hoy = d["campos"], self._hoy(ahora)
        if paso == "monto":
            c["monto"] = parse_monto(texto)
            return c["monto"] is not None
        if paso == "tipo":
            o = elegir_opcion(texto, d["opciones"])
            c["tipo"] = o
            return o is not None
        if paso == "concepto":
            numero = re.fullmatch(r"\D{0,3}\d{1,2}\D{0,2}", texto.strip())
            o = elegir_opcion(texto, d["opciones"]) if d["opciones"] and numero else next((x for x in d["opciones"] if _norm(x) == _norm(texto)), None)
            if o and _norm(o) == _norm(OTRO):                                      # «Otro»: ahora el concepto se escribe
                d["concepto_libre"], c["concepto"] = True, None
                return True
            c["concepto"] = o or " ".join(texto.split())[:200] or None
            return c["concepto"] is not None
        if paso == "pago":
            o = elegir_opcion(texto, d["opciones"])
            c["pago"] = ("efectivo" if o == "Efectivo" else "electronico") if o else parse_pago(texto)
            return c["pago"] is not None
        o = elegir_opcion(texto, d["opciones"]) if re.fullmatch(r"\D{0,3}\d{1,2}\D{0,2}", texto.strip()) else None
        c["fecha"] = str(hoy if o and o.startswith("Hoy") else hoy - datetime.timedelta(days=1) if o else parse_fecha(texto, hoy) or "") or None
        return c["fecha"] is not None

    def _rendirse(self, d, paso, texto, ahora):
        """Dos intentos sin entender la respuesta: se sigue con un valor por omisión que queda anotado (y el gasto en amarillo)."""
        c = d["campos"]
        d["dudoso"] = True
        if paso == "monto":
            d["abandonado"] = True
            d["notas"].append("No se entendió el monto.")
            c["monto"] = -1
        elif paso == "tipo":
            c["tipo"] = " ".join(texto.split())[:60] or "Por clasificar"
            d["notas"].append(f"Tipo escrito por el autor sin que coincida con el catálogo: «{c['tipo']}».")
        elif paso == "concepto":
            c["concepto"] = d.get("tienda") or "sin concepto"
            d["notas"].append("No se indicó el concepto.")
        elif paso == "pago":
            c["pago"] = "efectivo"
            d["notas"].append("No se entendió la forma de pago; se supuso efectivo.")
        elif paso == "fecha":
            c["fecha"] = d["fecha_msg"]
            d["notas"].append("No se entendió la fecha; se usó el día del mensaje.")

    # ----- registro
    def registrar_listos(self, ahora):
        for f in self.al.con.execute("SELECT chat_id, clave FROM aclaraciones WHERE estado='listo' AND clave LIKE 'g%'").fetchall():
            conv = self.al.aclaracion(f["chat_id"], f["clave"])
            d = conv["datos"]
            if d.get("siguiente_utc") and d["siguiente_utc"] > AL.iso(ahora):
                continue
            try:
                self._registrar(conv, ahora)
            except Exception as e:
                self.v_log(f"ERROR al registrar el gasto #{d['origen']}: {type(e).__name__}: {e}")
                self._reintento_registro(conv, ahora, f"{type(e).__name__}: {e}")

    def _reintento_registro(self, conv, ahora, motivo, definitivo=False):
        d = conv["datos"]
        d["intentos_reg"] = d.get("intentos_reg", 0) + 1
        c = d["campos"]
        nombre = d["autor"]["nombre"]
        datos = dict(tipo="gasto", personal=nombre, total=c.get("monto") if (c.get("monto") or 0) > 0 else None, fecha=c.get("fecha") or d["fecha_msg"])
        if definitivo or d["intentos_reg"] > len(REINTENTOS):
            self.al.error_anotar(conv["chat_id"], d["origen"], estado="error", intentos=d["intentos_reg"], motivo=motivo, ahora=ahora, **datos)
            self.al.aclaracion_guardar(conv["chat_id"], conv["clave"], "error", 0, d, ahora)
            self.v.avisar(f"No pude registrar el gasto de {nombre} (mensaje #{d['origen']}): {motivo}. Un administrador puede reenviarlo desde Revisión (opción «error tablero»).")
            return
        espera = REINTENTOS[d["intentos_reg"] - 1]
        d["siguiente_utc"] = AL.iso(ahora + datetime.timedelta(seconds=espera))
        self.al.error_anotar(conv["chat_id"], d["origen"], estado="reintentando", intentos=d["intentos_reg"], motivo=motivo, ahora=ahora, siguiente=d["siguiente_utc"], **datos)
        self.al.aclaracion_guardar(conv["chat_id"], conv["clave"], "listo", 0, d, ahora)
        self.v_log(f"Gasto #{d['origen']}: {motivo}; reintento en {espera} s.")

    def reiniciar(self, chat_id, message_id, ahora):
        """Un admin pulsó Reenviar en Revisión para un gasto cuyo registro falló."""
        conv = self.al.aclaracion(chat_id, f"g{message_id}")
        if conv and conv["estado"] in ("error", "listo"):
            conv["datos"]["intentos_reg"], conv["datos"]["siguiente_utc"] = 0, None
            self.al.aclaracion_guardar(chat_id, conv["clave"], "listo", 0, conv["datos"], ahora)

    def _registro(self, d):
        """Verde si todo se leyó o el autor lo contestó; amarillo si faltó algo (tipo o concepto sin contestar, respuesta no entendida o lectura dudosa)."""
        c, defectos = d["campos"], []
        tipo = c.get("tipo")
        if not tipo:
            tipo = "Por clasificar"
            defectos.append("tipo")
        concepto = c.get("concepto") or d.get("tienda") or "sin concepto"
        if not c.get("concepto"):
            defectos.append("concepto")
        pago = c.get("pago") or "efectivo"
        fecha = c.get("fecha") or d["fecha_msg"]
        notas = list(d["notas"])
        if defectos:
            notas.append("Faltó: " + ", ".join(defectos) + ".")
        estado = "amarillo" if (d.get("vencida") or defectos or d.get("dudoso")) else "verde"
        monto = round(c["monto"], 2)
        fuente = {"chat_id": d["chat_id"], "mensajes": [d["origen"], *d["reclamados"]], "fotos": [d["foto"]] if d.get("foto") else []}
        reg = {"id_origen": f"tg:g{d['chat_id']}:{d['origen']}", "fecha": fecha, "personal": d["autor"]["nombre"] or "Telegram", "tipo": tipo, "concepto": concepto,
               "efectivo": monto if pago == "efectivo" else 0, "electronico": monto if pago != "efectivo" else 0, "estado": estado,
               "observaciones": " ".join(notas), "fuente": fuente}
        return reg, pago

    def _registrar(self, conv, ahora):
        d = conv["datos"]
        chat, c = conv["chat_id"], d["campos"]
        if not c.get("monto") or c["monto"] <= 0:
            self.al.aclaracion_guardar(chat, conv["clave"], "cerrada", 0, d, ahora)
            self.v.decir(chat, "no pude registrar el gasto porque no tengo el monto. Escríbeme «@gasto» otra vez con el monto cuando puedas.", d["autor"], d["origen"])
            self.v.avisar(f"Gasto de {d['autor']['nombre']} (mensaje #{d['origen']}) sin registrar: faltó el monto.")
            return
        reg, pago = self._registro(d)
        resultado = self._enviar(reg, d)
        if resultado == "reintentar":
            return self._reintento_registro(conv, ahora, "no hubo respuesta del tablero")
        if resultado.startswith("error:"):
            return self._reintento_registro(conv, ahora, resultado[6:], definitivo=True)
        self.al.error_quitar(chat, d["origen"])
        self.al.aclaracion_guardar(chat, conv["clave"], "cerrada", 0, d, ahora)
        resumen = f"{dinero(reg['efectivo'] + reg['electronico'])}, {reg['tipo']}: {reg['concepto']}, {'efectivo' if pago == 'efectivo' else 'tarjeta o transferencia'}, {fecha_humana(reg['fecha'])}"
        if d.get("vencida"):
            texto = f"no tuve respuesta, así que registré el gasto con lo que había ({resumen}); queda en amarillo para revisarlo en el tablero."
        else:
            texto = f"listo, registré el gasto: {resumen}." + (" Quedó marcado para revisión." if reg["estado"] != "verde" else "")
        self.v.decir(chat, texto, d["autor"], d["origen"])
        self.v_log(f"Gasto registrado ({reg['estado']}): {resumen} ({d['autor']['nombre']}).")

    def _enviar(self, reg, d):
        if self.v.modo == "sombra":
            os.makedirs(os.path.dirname(self.v.sombra), exist_ok=True)
            with open(self.v.sombra, "a", encoding="utf-8") as f:
                f.write(json.dumps({"hora": AL.iso(self.v.reloj()), "reporte": f"g{d['origen']}", "tabla": "egresos", "registros": [reg]}, ensure_ascii=False) + "\n")
            return "sombra"
        try:
            codigo, resp = self.api.agregar("egresos", [reg])
        except ErrorRed as e:
            self.v_log(f"AVISO: el tablero no respondió ({e})")
            return "reintentar"
        if codigo == 200:
            return "registrado"
        if codigo >= 500 or codigo == 429:
            return "reintentar"
        return f"error:el tablero respondió {codigo}: {resp.get('error') or resp}"
