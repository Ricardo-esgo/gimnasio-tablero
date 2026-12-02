"""Recordatorios del bot en el grupo de cierres cuando falta el cierre del turno del día.

  Lunes a viernes   M: 15:30 y 16:00      V: 23:00 y 23:30
  Sábado            M: 14:30 y 15:00      V: 19:30 y 20:00
  Domingo           ninguno (no hay cierres)

El primer recordatorio usa una frase amable y el segundo una firme (hay 20 de cada una; se elige al azar sin repetir las últimas usadas, para
que no parezca un mensaje programado). «Recibido» lo decide quien llama: el cierre ya está registrado o llegó en este reporte.
Si el programa estuvo apagado, un recordatorio atrasado todavía sale hasta 3 horas después de su segunda hora; luego ya no tiene caso.
"""
import datetime
import random

T = datetime.time
HORARIOS = {"M": ((T(15, 30), T(16, 0)), (T(14, 30), T(15, 0))), "V": ((T(23, 0), T(23, 30)), (T(19, 30), T(20, 0)))}   # (entre semana, sábado)
GRACIA = datetime.timedelta(hours=3)
RECUERDA_ULTIMAS = 12

AMABLES = [
    "Muchachos, he notado que aún no comparten el cierre del turno {turno}. Por favor no dejen de enviarlo hoy.",
    "Hola, chicos, espero que estén teniendo un excelente día. Les pido un esfuerzo adicional para que me compartan el cierre de la {momento} de hoy.",
    "{saludo}, odio tener que ser yo quien les recuerde que es necesario que compartan el cierre del turno {turno}. ¿Me lo pasan cuando puedan?",
    "{saludo}, equipo. Sigo esperando el cierre de la {momento}, ¿me lo mandan en cuanto se pueda? ¡Gracias!",
    "Oigan, creo que se les pasó el cierre del turno {turno} de hoy. Cuando tengan un momento me lo comparten, por favor.",
    "{responsable}, ¿cómo va todo? Todavía no me llega el cierre de la {momento}. ¿Me ayudas a mandarlo?",
    "Un recordatorio amable: falta el cierre del turno {turno}. No tiene que ser perfecto, con la foto de la libreta y la de la pantalla me basta.",
    "Chicos, ¿todo bien por ahí? Aún no veo el cierre de la {momento}. Cuando puedan, me mandan la libreta y la pantalla del sistema. ¡Gracias!",
    "{saludo}. Paso a recordarles con cariño que el cierre del turno {turno} sigue pendiente. ¡Cuento con ustedes!",
    "Sé que el día se puede poner pesado, pero no quiero que se nos pase el cierre de la {momento}. ¿Me lo comparten cuando puedan?",
    "Muchachos, una ayudadita: todavía falta el cierre del turno {turno} de hoy. ¡Gracias de antemano!",
    "Hola de nuevo. Sigo sin ver el cierre de la {momento}; si ya lo tienen listo, me lo pueden mandar por aquí.",
    "¿Les ayudo con algo para el cierre del turno {turno}? Aún no me llega y quiero asegurarme de que no se quede sin registrar.",
    "{saludo}. Falta el cierre de la {momento} de hoy; con la foto de la libreta y la de la pantalla del sistema me basta. ¡Gracias, equipo!",
    "Equipo, si ya cerraron el turno {turno}, me pasan las fotos cuando puedan, por favor. Si hubo algún problema, avísenme y lo vemos.",
    "Nada grave, solo un recordatorio: el cierre de la {momento} todavía no ha llegado. ¡Gracias por su apoyo!",
    "Chicos, ya casi se nos va el día y aún no tengo el cierre del turno {turno}. ¿Me lo comparten, porfa?",
    "{saludo} a todos. Les escribo para pedirles, con mucho gusto, el cierre del turno {turno}. Mil gracias.",
    "Oigan, no quiero ser insistente, pero el cierre de la {momento} sigue pendiente. ¿Lo mandan hoy? ¡Gracias!",
    "Ojalá el turno {turno} haya salido muy bien. Cuando tengan chance, súbanme el cierre y quedamos al día. ¡Gracias!",
]

FIRMES = [
    "Falta el cierre del turno {turno} de hoy. Envíenlo ahora.",
    "{saludo}. Sigo sin recibir el cierre de la {momento} de hoy. Mándenlo ya.",
    "Les recuerdo que el cierre del turno {turno} es obligatorio y todavía no llega. Súbanlo en este momento.",
    "El cierre de la {momento} sigue sin llegar. Quiero la libreta y la pantalla del sistema en este chat, ahora.",
    "Ya pasó la hora y no tengo el cierre del turno {turno}. Envíenlo de inmediato.",
    "{responsable}, falta tu cierre de la {momento}. Envíalo ahora mismo.",
    "No es opcional: el cierre del turno {turno} debe estar en este grupo hoy. Envíenlo sin más tardanza.",
    "Sigo esperando el cierre de la {momento}. Foto de la libreta y de la pantalla, aquí, ya.",
    "Último aviso por ahora: el cierre del turno {turno} no ha llegado. Quiero verlo en este chat cuanto antes.",
    "El cierre de la {momento} sigue pendiente. Cumplan con enviarlo hoy.",
    "Necesito el cierre del turno {turno} y lo necesito ya. No lo dejen para mañana.",
    "{saludo}. Sin el cierre de la {momento} no puedo registrar el día. Mándenlo ahora.",
    "El cierre del turno {turno} está atrasado. Envíenlo en los próximos minutos.",
    "Les repito: falta el cierre de la {momento} de hoy. Es parte del trabajo del turno, así que envíenlo ya.",
    "Atención: el cierre del turno {turno} sigue sin llegar. Quiero las fotos en este grupo, sin pretextos.",
    "Basta de esperar: el cierre de la {momento} debe subirse ahora.",
    "El cierre no se puede quedar para después. El del turno {turno} de hoy: envíenlo ahora y sin excusas.",
    "Aún no recibo el cierre de la {momento}. Mándenlo en este momento y avisen si hay algún problema.",
    "No hay cierre del turno {turno} y ya es tarde. Háganlo hoy mismo, no mañana.",
    "Cierre de la {momento}: pendiente. Súbanlo de inmediato, que ya es tarde.",
]


def horarios_del_dia(fecha):
    """{turno: (hora del 1.er recordatorio, hora del 2.º)}; vacío los domingos."""
    dia = fecha.weekday()
    if dia == 6:
        return {}
    return {turno: horas[1 if dia == 5 else 0] for turno, horas in HORARIOS.items()}


def a_recordar(local, enviados):
    """-> [(turno, n)] que toca mandar ahora. `enviados`: conjunto de (turno, n) ya resueltos hoy. Solo el último recordatorio vencido de cada turno."""
    salida = []
    for turno, (h1, h2) in horarios_del_dia(local.date()).items():
        vencidos = [n for n, h in ((1, h1), (2, h2)) if local.time() >= h]
        if not vencidos or local >= datetime.datetime.combine(local.date(), h2, local.tzinfo) + GRACIA:
            continue
        n = max(vencidos)
        if (turno, n) not in enviados:
            salida.append((turno, n, vencidos))
    return salida


def redactar(turno, n, local, personal, rng, usadas=()):
    """-> (id de la frase, texto). 1.er recordatorio amable, 2.º firme; no repite las `usadas` recientemente."""
    banco, prefijo = (AMABLES, "a") if n == 1 else (FIRMES, "f")
    libres = [i for i in range(len(banco)) if f"{prefijo}{i}" not in usadas] or list(range(len(banco)))
    i = rng.choice(libres)
    nombre = next((k for k, v in personal.items() if v == turno and not k.isdigit()), None)
    saludo = "Buenos días" if local.hour < 12 else "Buenas tardes" if local.hour < 19 else "Buenas noches"
    texto = banco[i].format(turno="matutino" if turno == "M" else "vespertino", momento="mañana" if turno == "M" else "tarde",
                            saludo=saludo, responsable=nombre.capitalize() if nombre else "Equipo")
    return f"{prefijo}{i}", texto


class Recordatorios:
    def __init__(self, almacen, zona, alias, personal, rng=None):
        self.al, self.zona, self.alias, self.personal = almacen, zona, alias, personal
        self.rng = rng or random.Random()

    def _clave(self, fecha, turno, n):
        return f"ia_recordatorio:{fecha}:{turno}:{n}"

    def revisar(self, ahora, recibido, log=print):
        """Encola en el chat de cierres los recordatorios que toquen. `recibido(fecha, turno)` -> bool, solo se llama si hay uno vencido."""
        local = ahora.astimezone(self.zona)
        fecha = local.date().isoformat()
        ya = {(t, n) for t in ("M", "V") for n in (1, 2) if self.al.estado_valor(self._clave(fecha, t, n))}
        mandados = []
        for turno, n, vencidos in a_recordar(local, ya):
            if recibido(fecha, turno):
                for v in vencidos:
                    self.al.guardar_estado(self._clave(fecha, turno, v), "recibido")
                continue
            usadas = (self.al.estado_valor("ia_frases") or "").split(",")
            frase, texto = redactar(turno, n, local, self.personal() if callable(self.personal) else self.personal, self.rng, usadas)
            self.al.encolar_salida(self.alias, texto)
            for v in vencidos:
                self.al.guardar_estado(self._clave(fecha, turno, v), "enviado")
            self.al.guardar_estado("ia_frases", ",".join((usadas + [frase])[-RECUERDA_ULTIMAS:]).strip(","))
            log(f"Recordatorio {n} del turno {turno} enviado a «{self.alias}»: {texto}")
            mandados.append((turno, n, texto))
        return mandados
