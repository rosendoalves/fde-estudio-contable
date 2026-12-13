"""Adaptador / capa anticorrupción del sistema legacy (PE5).

Convierte las respuestas "sucias" del ERP legacy (src/legacy_erp.py) en modelos Pydantic limpios,
y traduce en sentido inverso lo que el sistema viejo espera recibir (período MM/AAAA, mayúsculas).
El resto del sistema (backend, servidor MCP, agente) solo ve estos modelos.

Tipos de suciedad que normaliza (cada uno con su prueba en tests/test_integration.py):
  1. Fechas en tres formatos: DD/MM/AAAA, AAAAMMDD y AAAA-MM-DD            -> datetime.date
  2. Nulos escritos de cuatro maneras: None, "", "NULL", "-"               -> None
  3. Montos como texto con miles y coma decimal: "1.234,50", "$ 1.234,50" -> float
  4. Mayúsculas y abreviaturas inconsistentes: "I.V.A.", "iva", "Ing. Brutos", "MONOT" -> enum
  5. CUIT con guiones o espacios: "30-77777777-1", "30 71234567 9"        -> 11 dígitos
  6. Códigos de estado viejos: "P", "PEND", "PRY", "PRES"                  -> pendiente/proyectada/presentada
  7. Períodos en dos formatos: "10/2026" y "202610"                        -> "2026-10"
  8. Espacios sobrantes y mayúsculas en nombres y usuarios: "  FERRETERIA ... " -> "Ferreteria ...", " tomas" -> "tomas"
  9. Errores de negocio con HTTP 200 y RC != "00"                          -> LegacyBusinessError

Una fila que no se puede normalizar NO rompe la consulta: se descarta, se registra en el log y se
cuenta (ver `adapt_many`). Así un registro corrupto del ERP no deja al agente sin respuesta.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from typing import Annotated, Any, Callable, Literal, Optional, TypeVar

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError

log = logging.getLogger("legacy_adapter")

NULL_TOKENS = {"", "NULL", "-", "N/A", "NONE"}
TAX_ALIASES = {
    "IVA": "IVA",
    "IIBB": "IIBB", "INGBRUTOS": "IIBB", "INGRESOSBRUTOS": "IIBB",
    "TEM": "TEM", "TRIBUTOECONOMICOMUNICIPAL": "TEM",
    "MONOT": "MONOTRIBUTO", "MONOTRIBUTO": "MONOTRIBUTO",
}
STATUS_ALIASES = {"P": "pendiente", "PEND": "pendiente", "PENDIENTE": "pendiente",
                  "PRY": "proyectada", "PROYECTADA": "proyectada",
                  "PRES": "presentada", "PRESENTADA": "presentada"}
REGIME_ALIASES = {"RI": "responsable_inscripto", "RESPONSABLEINSCRIPTO": "responsable_inscripto",
                  "MONOTRIBUTO": "monotributo", "MONOT": "monotributo", "MT": "monotributo"}
LEGAL_SUFFIXES = {"SRL", "SA", "SAS", "S.A.", "S.R.L.", "S.A.S."}


class AdapterError(ValueError):
    """Un valor del legacy que no se reconoce (no se inventa un valor por defecto)."""


class LegacyBusinessError(RuntimeError):
    """El legacy contestó HTTP 200 pero con un código de error de negocio (RC != "00")."""

    def __init__(self, rc: str, msg: str):
        super().__init__(f"El sistema del estudio rechazó el pedido (RC {rc}): {msg}")
        self.rc, self.msg = rc, msg


# ----------------------------------------------------------- normalizadores --

def normalize_null(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, str) and value.strip().upper() in NULL_TOKENS:
        return None
    return value


def parse_date(value: Any) -> Optional[dt.date]:
    value = normalize_null(value)
    if value is None or isinstance(value, dt.date):
        return value
    text = str(value).strip()
    for fmt in ("%d/%m/%Y", "%Y%m%d", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise AdapterError(f"fecha no reconocida: {value!r}")


def parse_amount(value: Any) -> Optional[float]:
    value = normalize_null(value)
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("$", "").replace(" ", "")
    if re.fullmatch(r"-?\d{1,3}(\.\d{3})*(,\d+)?", text) or re.fullmatch(r"-?\d+,\d+", text):
        text = text.replace(".", "").replace(",", ".")          # formato argentino 1.234,50
    elif not re.fullmatch(r"-?\d+(\.\d+)?", text):              # formato "1234.50" también vale
        raise AdapterError(f"monto no reconocido: {value!r}")
    return round(float(text), 2)


def _key(value: str) -> str:
    return re.sub(r"[^A-Z]", "", str(value).upper())


def normalize_tax(value: Any) -> str:
    tax = TAX_ALIASES.get(_key(value))
    if tax is None:
        raise AdapterError(f"impuesto no reconocido: {value!r}")
    return tax


def normalize_status(value: Any) -> str:
    status = STATUS_ALIASES.get(_key(value or ""))
    if status is None:
        raise AdapterError(f"estado no reconocido: {value!r}")
    return status


def normalize_regime(value: Any) -> str:
    regime = REGIME_ALIASES.get(_key(value or ""))
    if regime is None:
        raise AdapterError(f"régimen no reconocido: {value!r}")
    return regime


def normalize_cuit(value: Any) -> str:
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) != 11:
        raise AdapterError(f"CUIT inválido: {value!r}")
    return digits


def parse_period(value: Any) -> str:
    text = str(normalize_null(value) or "").strip()
    for pattern, order in ((r"(\d{2})/(\d{4})", "my"), (r"(\d{4})(\d{2})", "ym"), (r"(\d{4})-(\d{2})", "ym")):
        m = re.fullmatch(pattern, text)
        if m:
            year, month = (m.group(2), m.group(1)) if order == "my" else (m.group(1), m.group(2))
            if 1 <= int(month) <= 12:
                return f"{year}-{month}"
    raise AdapterError(f"período no reconocido: {value!r}")


def to_legacy_period(period: str) -> str:
    """"2026-10" -> "10/2026" (el único formato que acepta el ERP al consultar)."""
    year, month = period.split("-")
    return f"{month}/{year}"


def clean_text(value: Any) -> Optional[str]:
    value = normalize_null(value)
    if value is None:
        return None
    text = " ".join(str(value).split())
    if text.isupper() or text.islower():   # todo en mayúsculas o todo en minúsculas -> Tipo Título
        words = []
        for w in text.split(" "):
            words.append(w.upper() if w.upper() in LEGAL_SUFFIXES else w.capitalize() if not w.startswith("(")
                         else "(" + w[1:].capitalize())
        text = " ".join(words)
    return text


def normalize_user_id(value: Any) -> Optional[str]:
    value = normalize_null(value)
    return None if value is None else str(value).strip().lower()


def check_rc(payload: dict) -> dict:
    """El legacy puede devolver 200 con un error de negocio adentro."""
    rc = str(payload.get("RC", "")).strip()
    if rc != "00":
        raise LegacyBusinessError(rc or "??", str(payload.get("MSG", "sin detalle")).strip())
    return payload


# ----------------------------------------------------------- modelos limpios --

Cuit = Annotated[str, BeforeValidator(normalize_cuit), Field(pattern=r"^\d{11}$")]
Period = Annotated[str, BeforeValidator(parse_period), Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]
Amount = Annotated[Optional[Annotated[float, Field(ge=0)]], BeforeValidator(parse_amount)]
LegacyDate = Annotated[Optional[dt.date], BeforeValidator(parse_date)]
UserId = Annotated[Optional[str], BeforeValidator(normalize_user_id)]


class _Clean(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Client(_Clean):
    cuit: Cuit
    name: Annotated[str, BeforeValidator(clean_text), Field(min_length=2)]
    regime: Annotated[Literal["monotributo", "responsable_inscripto"], BeforeValidator(normalize_regime)]
    assigned_to: Annotated[str, BeforeValidator(normalize_user_id)]
    sample_dir: Annotated[Optional[str], BeforeValidator(normalize_null)] = None
    updated_on: LegacyDate = None


class Obligation(_Clean):
    id: int
    cuit: Cuit
    tax: Annotated[Literal["IVA", "IIBB", "TEM", "MONOTRIBUTO"], BeforeValidator(normalize_tax)]
    period: Period
    due_date: Annotated[dt.date, BeforeValidator(parse_date)]
    status: Annotated[Literal["pendiente", "proyectada", "presentada"], BeforeValidator(normalize_status)]
    projected_amount: Amount = None


class Projection(_Clean):
    id: int
    cuit: Cuit
    period: Period
    total_due: Annotated[float, BeforeValidator(parse_amount), Field(ge=0)]
    requested_by: UserId = None
    approved_by: UserId = None
    created_at: str


def adapt_client(raw: dict) -> Client:
    return Client(cuit=raw.get("CM_TAXID"), name=raw.get("CM_NAME"), regime=raw.get("CM_COND"),
                  assigned_to=raw.get("CM_ASSIGNED"), sample_dir=raw.get("CM_CSVPATH"),
                  updated_on=raw.get("CM_UPDATED"))


def adapt_obligation(raw: dict) -> Obligation:
    return Obligation(id=raw.get("DS_ID"), cuit=raw.get("DS_TAXID"), tax=raw.get("DS_TAX"),
                      period=raw.get("DS_PERIOD"), due_date=raw.get("DS_DUEDATE"), status=raw.get("DS_STATUS"),
                      projected_amount=raw.get("DS_AMOUNT"))


def adapt_projection(raw: dict) -> Projection:
    return Projection(id=raw.get("PL_ID"), cuit=raw.get("PL_TAXID"), period=raw.get("PL_PERIOD"),
                      total_due=raw.get("PL_TOTAL"), requested_by=raw.get("PL_REQBY"),
                      approved_by=raw.get("PL_APPBY"), created_at=str(raw.get("PL_CREATED") or ""))


T = TypeVar("T")


def adapt_many(rows: list[dict], fn: Callable[[dict], T]) -> tuple[list[T], list[dict]]:
    """Adapta una lista de filas; las que no se pueden normalizar se descartan y se devuelven aparte."""
    ok, dropped = [], []
    for raw in rows:
        try:
            ok.append(fn(raw))
        except (ValidationError, AdapterError) as err:
            log.warning("fila del legacy descartada: %s | %s", raw, str(err).splitlines()[0])
            dropped.append(raw)
    return ok, dropped
