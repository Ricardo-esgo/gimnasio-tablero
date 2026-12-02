"""Calendario de los gastos recurrentes: cuándo les toca. Solo cálculo de fechas (sin base de datos), lo usan las pantallas y el proceso diario.

Periodicidades: diario, semanal (un día de la semana), quincenal (cada 14 días: una semana sí y otra no, el mismo día), mensual, bimensual,
trimestral y anual. Las que no son diarias ni semanales parten de una fecha ancla (`primera_fecha`); si el día no existe en un mes
(31 de febrero) se usa el último día de ese mes, siempre contando desde el día del ancla (31 ene -> 28 feb -> 31 mar).
"""
import calendar
import datetime

DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")   # igual que date.weekday(): lunes = 0
PERIODOS = ("diario", "semanal", "quincenal", "mensual", "bimensual", "trimestral", "anual")
CON_FECHA = ("quincenal", "mensual", "bimensual", "trimestral", "anual")
MESES = {"mensual": 1, "bimensual": 2, "trimestral": 3, "anual": 12}


def fecha(texto):
    return datetime.date.fromisoformat(texto) if isinstance(texto, str) and texto else None


def mas_meses(d, n):
    """El mismo día n meses después; si ese mes no tiene el día, su último día."""
    indice = d.year * 12 + (d.month - 1) + n
    anio, mes = divmod(indice, 12)
    return datetime.date(anio, mes + 1, min(d.day, calendar.monthrange(anio, mes + 1)[1]))


def proxima(g, desde):
    """Primera fecha >= `desde` (date) en que toca el gasto `g` (dict con periodicidad, dia_semana, primera_fecha). None si no se puede calcular."""
    per = g["periodicidad"]
    primera = fecha(g.get("primera_fecha"))
    if per in ("diario", "semanal"):
        d0 = primera if primera and primera > desde else desde
        if per == "diario":
            return d0
        return d0 + datetime.timedelta(days=(DIAS.index(g["dia_semana"]) - d0.weekday()) % 7)
    if primera is None:
        return None
    if per == "quincenal":
        if primera >= desde:
            return primera
        return primera + datetime.timedelta(days=14 * -(-(desde - primera).days // 14))
    paso = MESES[per]
    k = 0
    while k < 4000:
        o = mas_meses(primera, k * paso)
        if o >= desde:
            return o
        k += 1
    return None


def toca(g, dia):
    """¿Le toca al gasto `g` exactamente el día `dia`? (se usa para decidir qué generar ese día)"""
    return proxima(g, dia) == dia


def descripcion(g):
    if g["periodicidad"] == "diario":
        return "Diario"
    if g["periodicidad"] == "semanal":
        return "Semanal · " + g["dia_semana"]
    return g["periodicidad"].capitalize() + " · desde " + g["primera_fecha"]
