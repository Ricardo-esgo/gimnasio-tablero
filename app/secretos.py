"""Claves que se crean solas.

El tablero necesita tres claves: SESSION_SECRET (firma las sesiones), API_TOKEN_ESCRITURA y API_TOKEN_LECTURA (la API). Si no se definen en el
compose, el tablero crea una aleatoria de 32 bytes la primera vez y la guarda en DB_DIR/secretos/ (carpeta solo del usuario del contenedor), de
modo que sobrevive a los reinicios y los demás contenedores que comparten la carpeta de datos (el lector con Claude) la pueden leer.
Una clave definida en el compose manda siempre sobre el archivo.
"""
import os
import secrets
import time

CARPETA = "secretos"
ARCHIVOS = {"SESSION_SECRET": "session_secret", "API_TOKEN_ESCRITURA": "api_token_escritura", "API_TOKEN_LECTURA": "api_token_lectura"}


def ruta(db_dir, variable):
    return os.path.join(db_dir, CARPETA, ARCHIVOS[variable])


def leer(db_dir, variable):
    try:
        with open(ruta(db_dir, variable), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def asegurar(db_dir, variable, valor_entorno=""):
    """-> (valor, origen): origen = «entorno» (la definió el compose), «archivo» (ya estaba guardada) o «nueva» (se acaba de crear)."""
    if (valor_entorno or "").strip():
        return valor_entorno.strip(), "entorno"
    guardada = leer(db_dir, variable)
    if guardada:
        return guardada, "archivo"
    destino = ruta(db_dir, variable)
    os.makedirs(os.path.dirname(destino), mode=0o700, exist_ok=True)
    nueva = secrets.token_urlsafe(32)                      # 32 bytes aleatorios
    try:
        fd = os.open(destino, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:                                # otro proceso la creó justo ahora
        return leer(db_dir, variable) or nueva, "archivo"
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(nueva + "\n")
    return nueva, "nueva"


def esperar(db_dir, variable, segundos=120, dormir=time.sleep, log=print):
    """Para los lectores: la clave la crea el tablero; si aún no existe, se espera a que la cree."""
    inicio, avisado = time.time(), False
    while True:
        valor = leer(db_dir, variable)
        if valor or time.time() - inicio >= segundos:
            return valor
        if not avisado:
            log(f"Esperando a que el tablero cree {variable} en {ruta(db_dir, variable)} (hasta {segundos:g} s)…")
            avisado = True
        dormir(2)
