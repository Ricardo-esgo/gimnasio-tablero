"""Cómo se le pide a Claude que lea un reporte. `ClaudeCLI` usa Claude Code en modo no interactivo (`claude -p`) con el token de suscripción
(CLAUDE_CODE_OAUTH_TOKEN, de `claude setup-token`). Cualquier objeto con el método `leer(fotos, mensajes)` sirve (así se prueba sin Claude)."""
import json
import os
import subprocess
import time

from . import contrato as CO


class ErrorLectura(Exception):
    pass


class ClaudeCLI:
    def __init__(self, ejecutable="claude", modelo=None, tiempo_max=600, intentos=3, dormir=time.sleep, correr=subprocess.run):
        self.ejecutable, self.modelo, self.tiempo_max, self.intentos = ejecutable, modelo, tiempo_max, intentos
        self.dormir, self.correr = dormir, correr

    def _llamar(self, prompt, carpetas):
        orden = [self.ejecutable, "-p", prompt, "--output-format", "json", "--allowedTools", "Read", "--max-turns", "20"]
        for c in carpetas:
            orden += ["--add-dir", c]
        if self.modelo:
            orden += ["--model", self.modelo]
        r = self.correr(orden, capture_output=True, text=True, timeout=self.tiempo_max, env=os.environ.copy())
        if r.returncode != 0:
            raise ErrorLectura(f"claude terminó con error {r.returncode}: {(r.stderr or r.stdout or '').strip()[:300]}")
        try:
            sobre = json.loads(r.stdout)
        except ValueError:
            return r.stdout
        if isinstance(sobre, dict) and sobre.get("is_error"):
            raise ErrorLectura(f"claude respondió con error: {str(sobre.get('result'))[:300]}")
        return sobre.get("result", "") if isinstance(sobre, dict) else r.stdout

    def preguntar(self, prompt, fotos=()):
        """Pregunta que debe responderse con un objeto JSON -> dict (solo texto, o con fotos [(nombre, ruta)] que Claude abre con Read). Lanza ErrorLectura si no se obtiene."""
        problema = None
        carpetas = sorted({os.path.dirname(os.path.abspath(r)) for _, r in fotos})
        if fotos:
            prompt += "\n\nFOTOS (ábrelas con la herramienta Read):\n" + "\n".join(f"- {n}: {r}" for n, r in fotos)
        for intento in range(1, 3):
            pedido = prompt if problema is None else prompt + f"\n\nTU RESPUESTA ANTERIOR NO SIRVIÓ: {problema}\nResponde SOLO con el JSON."
            try:
                crudo = CO.extraer_json(self._llamar(pedido, carpetas))
            except (subprocess.TimeoutExpired, ErrorLectura) as e:
                problema = str(e) or "tiempo agotado"
                continue
            if isinstance(crudo, dict):
                return crudo
            problema = "no entregaste un JSON válido"
        raise ErrorLectura(f"no se pudo interpretar el mensaje: {problema}")

    def leer(self, fotos, mensajes):
        """fotos: [(nombre, ruta)] -> lectura validada (dict). Reintenta si la respuesta no es JSON o no cumple el contrato."""
        prompt = CO.construir_prompt(fotos, mensajes)
        carpetas = sorted({os.path.dirname(os.path.abspath(r)) for _, r in fotos})
        nombres = [n for n, _ in fotos]
        problema = None
        for intento in range(1, self.intentos + 1):
            pedido = prompt if problema is None else (prompt + f"\n\nTU RESPUESTA ANTERIOR NO SIRVIÓ: {problema}\nCorrígela y responde SOLO con el JSON.")
            try:
                texto = self._llamar(pedido, carpetas)
            except (subprocess.TimeoutExpired, ErrorLectura) as e:
                problema = str(e) or "tiempo agotado"
                if intento < self.intentos:
                    self.dormir(5 * intento)
                continue
            crudo = CO.extraer_json(texto)
            if crudo is None:
                problema = "no entregaste un JSON válido"
                continue
            lectura, errores = CO.validar(crudo, nombres)
            if not errores:
                return lectura
            problema = "; ".join(errores[:8])
        raise ErrorLectura(f"no se pudo leer el reporte tras {self.intentos} intentos: {problema}")
