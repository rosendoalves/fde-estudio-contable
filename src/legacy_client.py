"""Cliente HTTP del ERP legacy (PE5): tokens OAuth2 por scope, reintentos con tope y errores claros.

- Pide un token con client credentials SOLO con el scope que necesita la operación (lectura o
  escritura) y lo guarda en memoria hasta 30 s antes de que venza.
- Reintenta los errores transitorios (sin conexión, timeout, 5xx, 429) con espera exponencial y un
  tope de intentos (LEGACY_MAX_ATTEMPTS, por defecto 3). Si se agota, levanta LegacyUnavailable:
  el agente lo informa al usuario en vez de romperse.
- Un 401 descarta el token guardado y reintenta una vez (por si venció en el medio).
- Un 403 (scope insuficiente) NO se reintenta: es un error de permisos, no de red.

Configuración (variables de entorno): LEGACY_BASE_URL, LEGACY_CLIENT_ID, LEGACY_AGENT_SECRET,
LEGACY_MAX_ATTEMPTS, LEGACY_TIMEOUT_S, LEGACY_BACKOFF_S.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any, Callable, Optional

import httpx

log = logging.getLogger("legacy_client")


class LegacyUnavailable(RuntimeError):
    """El ERP no respondió después de todos los intentos."""


class LegacyForbidden(RuntimeError):
    """El token no tiene el scope que pide la operación (HTTP 403)."""


class LegacyAuthError(RuntimeError):
    """Credenciales del agente rechazadas o scope no permitido para este cliente OAuth2."""


TRANSIENT_STATUS = {429, 500, 502, 503, 504}


class LegacyClient:
    def __init__(self, base_url: Optional[str] = None, client_id: Optional[str] = None,
                 client_secret: Optional[str] = None, transport: Optional[httpx.BaseTransport] = None,
                 max_attempts: Optional[int] = None, timeout_s: Optional[float] = None,
                 backoff_s: Optional[float] = None, sleep: Callable[[float], None] = time.sleep):
        self.base_url = base_url or os.getenv("LEGACY_BASE_URL", "http://127.0.0.1:8070")
        self.client_id = client_id or os.getenv("LEGACY_CLIENT_ID", "studio-agent")
        self.client_secret = client_secret or os.getenv("LEGACY_AGENT_SECRET", "dev-only-agent-secret")
        self.max_attempts = max_attempts or int(os.getenv("LEGACY_MAX_ATTEMPTS", "3"))
        self.backoff_s = backoff_s if backoff_s is not None else float(os.getenv("LEGACY_BACKOFF_S", "0.5"))
        self.sleep = sleep
        self.http = httpx.Client(base_url=self.base_url, transport=transport,
                                 timeout=timeout_s or float(os.getenv("LEGACY_TIMEOUT_S", "3")))
        self._tokens: dict[str, tuple[str, float]] = {}
        self.attempts: list[str] = []      # bitácora de intentos (sirve de evidencia en la demo)

    # ------------------------------------------------------------- tokens --
    def token(self, scope: str) -> str:
        cached = self._tokens.get(scope)
        if cached and cached[1] - 30 > time.time():
            return cached[0]
        resp = self.http.post("/token", data={"grant_type": "client_credentials", "client_id": self.client_id,
                                              "client_secret": self.client_secret, "scope": scope})
        if resp.status_code in (400, 401):
            raise LegacyAuthError(f"/token rechazó al cliente {self.client_id} (scope {scope}): {resp.text}")
        if resp.status_code >= 500 or resp.status_code == 429:
            raise httpx.HTTPStatusError(f"/token {resp.status_code}", request=resp.request, response=resp)
        data = resp.json()
        self._tokens[scope] = (data["access_token"], time.time() + data["expires_in"])
        return data["access_token"]

    # ------------------------------------------------------------ pedidos --
    def request(self, method: str, path: str, scope: str, *, params: Optional[dict] = None,
                json: Any = None, headers: Optional[dict] = None) -> dict:
        last_error, refreshed = "", False
        for attempt in range(1, self.max_attempts + 1):
            try:
                tok = self.token(scope)
                resp = self.http.request(method, path, params=params, json=json,
                                         headers={"Authorization": f"Bearer {tok}", **(headers or {})})
                if resp.status_code == 401 and not refreshed:
                    self._tokens.pop(scope, None)       # token vencido o revocado: se pide otro
                    refreshed = True
                    resp = self.http.request(method, path, params=params, json=json,
                                             headers={"Authorization": f"Bearer {self.token(scope)}",
                                                      **(headers or {})})
                if resp.status_code == 403:
                    raise LegacyForbidden(f"{method} {path} necesita otro scope: {resp.json().get('detail')}")
                if resp.status_code in TRANSIENT_STATUS:
                    raise httpx.HTTPStatusError(f"HTTP {resp.status_code}", request=resp.request, response=resp)
                resp.raise_for_status()
                self.attempts.append(f"{method} {path} intento {attempt}/{self.max_attempts}: {resp.status_code}")
                return resp.json()
            except (httpx.TransportError, httpx.HTTPStatusError) as err:
                last_error = f"{type(err).__name__}: {err}".splitlines()[0]
                self.attempts.append(f"{method} {path} intento {attempt}/{self.max_attempts}: {last_error}")
                log.warning("legacy %s %s intento %d/%d falló: %s", method, path, attempt, self.max_attempts,
                            last_error)
                if attempt < self.max_attempts:
                    wait = self.backoff_s * 2 ** (attempt - 1)
                    if isinstance(err, httpx.HTTPStatusError) and err.response.status_code == 429:
                        wait = min(float(err.response.headers.get("Retry-After", wait)), 10.0)
                    self.sleep(wait)
        raise LegacyUnavailable(f"El sistema del estudio no respondió después de {self.max_attempts} intentos "
                                f"({last_error}).")

    def get(self, path: str, **kw) -> dict:
        return self.request("GET", path, "lectura", **kw)

    def post(self, path: str, **kw) -> dict:
        return self.request("POST", path, "escritura", **kw)
