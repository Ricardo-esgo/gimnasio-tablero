"""Lectura de variables de entorno. Regla única: una variable vacía (o solo espacios) es lo mismo que una variable que no existe,
y entonces vale su valor por omisión. Así el compose puede escribir `X: ${X:-}` o no mencionar la variable, y el resultado es el mismo."""
import os

VERDAD = ("1", "true", "si", "sí", "yes", "verdadero", "on")
FALSO = ("0", "false", "no", "falso", "off", "apagado")


def texto(nombre, defecto="", entorno=None):
    valor = ((entorno if entorno is not None else os.environ).get(nombre) or "").strip()
    return valor or defecto


def si(nombre, defecto, entorno=None):
    """Sí/no. Vacío o un texto que no se entiende = el valor por omisión."""
    valor = texto(nombre, "", entorno).lower()
    if valor in VERDAD:
        return True
    if valor in FALSO:
        return False
    return defecto


def numero(nombre, defecto, entorno=None, tipo=float):
    valor = texto(nombre, "", entorno)
    if not valor:
        return defecto
    try:
        return tipo(valor)
    except ValueError:
        raise SystemExit(f"{nombre} debe ser un número (vale «{valor}»).")
