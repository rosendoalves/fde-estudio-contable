"""Backend del servidor MCP sobre el ERP legacy (PE5).

Implementa las MISMAS seis funciones que src/studio_system.py (el sistema simulado de la PE4), con
los mismos parámetros y la misma forma de respuesta, pero leyendo y escribiendo en el ERP legacy a
través de LegacyClient (OAuth2 + reintentos) y legacy_adapter (datos limpios). Por eso el servidor
MCP cambia de backend sin cambiar su contrato: el agente no se entera.

Errores que devuelve al agente (como StudioError, así el servidor MCP no se cae):
  - SystemUnavailable: el ERP no respondió tras los reintentos (el mensaje empieza con UNAVAILABLE_MARK).
  - permisos (403), credenciales del agente o errores de negocio del ERP (RC != "00").
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent))
from arca_csv import load_client  # noqa: E402
from contract import EngineInput  # noqa: E402
from legacy_adapter import (Client, LegacyBusinessError, adapt_client, adapt_many, adapt_obligation,  # noqa: E402
                            adapt_projection, check_rc, to_legacy_period)
from legacy_client import LegacyAuthError, LegacyClient, LegacyForbidden, LegacyUnavailable  # noqa: E402
from reference import compute  # noqa: E402
from studio_system import StudioError, _check_partner, _check_user  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
UNAVAILABLE_MARK = "SISTEMA_NO_DISPONIBLE"


class SystemUnavailable(StudioError):
    """El ERP no respondió: el agente debe avisar que no pudo completar la acción."""


_client: Optional[LegacyClient] = None


def client() -> LegacyClient:
    global _client
    if _client is None:
        _client = LegacyClient()
    return _client


def set_client(new_client: Optional[LegacyClient]) -> None:
    """Permite inyectar un cliente (pruebas)."""
    global _client
    _client = new_client


def _call(fn, *args, **kwargs) -> dict:
    """Traduce los errores de integración a errores que el agente entiende."""
    try:
        return check_rc(fn(*args, **kwargs))
    except LegacyUnavailable as err:
        raise SystemUnavailable(f"{UNAVAILABLE_MARK}: {err} No se completó la acción.") from err
    except LegacyForbidden as err:
        raise StudioError(f"Permiso denegado por el sistema del estudio: {err}") from err
    except LegacyAuthError as err:
        raise StudioError(f"El agente no pudo autenticarse contra el sistema del estudio: {err}") from err
    except LegacyBusinessError as err:
        raise StudioError(str(err)) from err


def _get_client(cuit: str) -> Client:
    try:
        payload = _call(client().get, f"/api/v1/customers/{cuit}")
    except StudioError as err:
        if "RC 10" in str(err):
            raise StudioError(f"No existe un cliente con CUIT {cuit} en el sistema del estudio.") from err
        raise
    return adapt_client(payload["DATA"])


def _obligations(period: str, cuit: Optional[str] = None) -> list:
    params = {"period": to_legacy_period(period)} | ({"taxid": cuit} if cuit else {})
    rows, _dropped = adapt_many(_call(client().get, "/api/v1/duedates", params=params)["DATA"], adapt_obligation)
    return sorted(rows, key=lambda o: (o.due_date, o.id))


# ------------------------------------------------------------- lectura --

def list_clients() -> list[dict]:
    clients, _ = adapt_many(_call(client().get, "/api/v1/customers")["DATA"], adapt_client)
    return [{"cuit": c.cuit, "name": c.name, "regime": c.regime, "assigned_to": c.assigned_to,
             "has_arca_csv": c.sample_dir is not None} for c in sorted(clients, key=lambda c: c.name)]


def get_client_status(cuit: str, period: str) -> dict:
    c = _get_client(cuit)
    obligations = _obligations(period, cuit)
    proj = _call(client().get, "/api/v1/projections", params={"taxid": cuit, "period": to_legacy_period(period)})
    projections, _ = adapt_many(proj["DATA"], adapt_projection)
    last = projections[0] if projections else None
    return {
        "client": {"cuit": c.cuit, "name": c.name, "regime": c.regime, "assigned_to": c.assigned_to,
                   "has_arca_csv": c.sample_dir is not None},
        "period": period,
        "obligations": [{"tax": o.tax, "due_date": o.due_date.isoformat(), "status": o.status,
                         "projected_amount": o.projected_amount} for o in obligations],
        "registered_projection": ({"total_due": last.total_due, "approved_by": last.approved_by,
                                   "created_at": last.created_at} if last else None),
        "notices_sent_to_client": int(proj.get("NOTICES") or 0),
    }


def list_due_obligations(period: str, status: Optional[str] = None) -> list[dict]:
    names = {c["cuit"]: c["name"] for c in list_clients()}
    rows = [o for o in _obligations(period) if status is None or o.status == status]
    return [{"cuit": o.cuit, "name": names.get(o.cuit, "?"), "tax": o.tax, "due_date": o.due_date.isoformat(),
             "status": o.status, "projected_amount": o.projected_amount} for o in rows]


def preview_projection(cuit: str, period: str) -> dict:
    """Mismo cálculo determinístico que la PE4: el ERP solo aporta los datos del cliente."""
    c = _get_client(cuit)
    if c.sample_dir is None:
        raise StudioError(f"{c.name} todavía no tiene los CSV de ARCA descargados: "
                          "no se puede proyectar. Pedile al auxiliar asignado que los descargue.")
    data = load_client(ROOT / c.sample_dir)
    result = compute(EngineInput(**data, query="proyeccion para el agente", period=period))
    return {"cuit": cuit, "name": c.name, "regime": c.regime, "period": period, **result}


# ----------------------------------------------------------- escritura --

def _write_headers(requested_by: str, approved_by: str) -> dict:
    # El ERP registra en su bitácora al agente (sub del token) y a la persona en cuyo nombre actúa.
    return {"X-On-Behalf-Of": requested_by, "X-Approved-By": approved_by}


def register_projection(cuit: str, period: str, requested_by: str, approved_by: str) -> dict:
    _check_user(requested_by)
    _check_partner(approved_by)
    projection = preview_projection(cuit, period)
    payload = _call(client().post, "/api/v1/projections", headers=_write_headers(requested_by, approved_by),
                    json={"TAXID": cuit, "PERIOD": to_legacy_period(period), "TOTAL": projection["total"],
                          "TAXES": projection["taxes"], "DETAIL": projection})
    return {"projection_id": int(payload["ID"]), "status": "registrada", "total_due": projection["total"],
            "taxes": projection["taxes"], "approved_by": approved_by}


def send_projection_to_client(cuit: str, period: str, message: str, requested_by: str, approved_by: str) -> dict:
    _check_user(requested_by)
    _check_partner(approved_by)
    status = get_client_status(cuit, period)
    reg = status["registered_projection"]
    if reg is None:
        raise StudioError(f"No hay una proyección registrada para {status['client']['name']} en {period}: "
                          "primero hay que registrarla (register_projection).")
    payload = _call(client().post, "/api/v1/notices", headers=_write_headers(requested_by, approved_by),
                    json={"TAXID": cuit, "PERIOD": to_legacy_period(period), "MSG": message,
                          "TOTAL": reg["total_due"]})
    return {"notice_id": int(payload["ID"]), "status": "enviado (simulado)", "to": status["client"]["name"],
            "total_due": reg["total_due"], "approved_by": approved_by}
