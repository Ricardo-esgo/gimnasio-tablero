"""Cliente de la API del tablero (POST /api/v1/ingresos). Solo biblioteca estándar."""
import json
import urllib.error
import urllib.request


class ErrorRed(Exception):
    """No hubo respuesta del tablero (apagado, sin red): se reintenta más tarde."""


class ApiKpis:
    def __init__(self, url, token, tiempo_espera=30):
        self.url = url.rstrip("/")
        self.token = token
        self.tiempo_espera = tiempo_espera

    def agregar(self, tabla, registros):
        """-> (código HTTP, cuerpo JSON). El lote entra completo o no entra."""
        req = urllib.request.Request(f"{self.url}/api/v1/{tabla}", json.dumps({"registros": registros}).encode(),
                                     {"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.tiempo_espera) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, {"error": e.reason}
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            raise ErrorRed(f"{type(e).__name__}: {e}")

    def consultar(self, tabla, mes):
        """GET /api/v1/<tabla>?mes=AAAA-MM -> lista de filas. Lanza ErrorRed si no hay respuesta."""
        req = urllib.request.Request(f"{self.url}/api/v1/{tabla}?mes={mes}", headers={"Authorization": f"Bearer {self.token}"})
        try:
            with urllib.request.urlopen(req, timeout=self.tiempo_espera) as r:
                return json.loads(r.read() or b"{}").get("filas", [])
        except (urllib.error.URLError, OSError, TimeoutError, ValueError) as e:
            raise ErrorRed(f"{type(e).__name__}: {e}")

    def catalogos(self):
        """GET /api/v1/catalogos -> {"tipos": [...], "conceptos": {tipo: [...]}, "personal": [...]} con lo que ya hay en los gastos. Lanza ErrorRed."""
        req = urllib.request.Request(f"{self.url}/api/v1/catalogos", headers={"Authorization": f"Bearer {self.token}"})
        try:
            with urllib.request.urlopen(req, timeout=self.tiempo_espera) as r:
                return json.loads(r.read() or b"{}")
        except (urllib.error.URLError, OSError, TimeoutError, ValueError) as e:
            raise ErrorRed(f"{type(e).__name__}: {e}")
