"""Reglas de turno (hora de México). Ver el roadmap, sección «Turnos de los cierres que genera el bot»."""
import datetime

HORA_V_DESDE = datetime.time(21, 30)
HORA_V_HASTA = datetime.time(23, 30, 59)       # el minuto 23:30 todavía cuenta


def zona(nombre):
    """Zona horaria por nombre; si el sistema no la trae, México central (UTC-6, sin horario de verano desde 2022)."""
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(nombre)
    except Exception:
        return datetime.timezone(datetime.timedelta(hours=-6))


def turno_de_llegada(llegada, qa=False):
    """Turno de un REPORTE DE CIERRE según su hora de llegada: de 21:30 a 23:30 es V; cualquier otro horario es M.
    En QA (una hora = un día) la ventana de V son los minutos 40 a 50 de cada hora."""
    if qa:
        return "V" if 40 <= llegada.minute <= 50 else "M"
    t = llegada.time()
    return "V" if HORA_V_DESDE <= t <= HORA_V_HASTA else "M"


def turno_en_servicio(momento):
    """Turno en el que ocurre un AVISO DE PAGO (llega durante el turno): M de 6:00 a 15:00, V de 15:00 a 23:00.
    Fuera de ese horario devuelve (None, fecha_sugerida): antes de las 6:00 se atribuye al V del día anterior; después de las 23:00,
    al V de ese mismo día. Quien lo use debe tratar el None como duda."""
    t = momento.time()
    if datetime.time(6, 0) <= t < datetime.time(15, 0):
        return "M", momento.date()
    if datetime.time(15, 0) <= t < datetime.time(23, 0):
        return "V", momento.date()
    if t < datetime.time(6, 0):
        return None, momento.date() - datetime.timedelta(days=1)
    return None, momento.date()
