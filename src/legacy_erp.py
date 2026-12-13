"""Sistema LEGACY del estudio, simulado (PE5): una API vieja con datos sucios y OAuth2.

Representa el sistema de gestión contable "de escritorio" que usan muchos estudios (tipo Holistor o
Tango Estudios) al que alguien le puso una API HTTP encima: nombres de campos crípticos (CM_TAXID,
DS_DUEDATE...), fechas en varios formatos, montos como texto con coma decimal, nulos escritos de
cuatro maneras, mayúsculas inconsistentes y errores de negocio que vuelven con HTTP 200 y un código
RC distinto de "00". El agente NUNCA ve estos datos crudos: pasan por src/legacy_adapter.py.

Autenticación: POST /token con OAuth2 "client credentials" (RFC 6749 §4.4). Devuelve un JWT de 15
minutos con `aud` = esta API y los scopes pedidos. Scopes:
    lectura       GET de clientes, vencimientos, proyecciones y avisos
    escritura     registrar proyecciones y encolar avisos al cliente
    presentacion  marcar una DDJJ como presentada  (al agente se le niega a propósito)

Límites: 60 pedidos por minuto por client_id (429 + Retry-After). Para simular una caída,
POST /admin/outage (solo si LEGACY_ENABLE_ADMIN=1) hace que la API conteste 503.

Uso:
    uvicorn legacy_erp:app --app-dir src --port 8070
    python src/legacy_erp.py --port 8070          # equivalente
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sqlite3
import sys
import threading
import time
import unicodedata
import uuid
from collections import defaultdict, deque
from pathlib import Path
from typing import Optional

import jwt
from fastapi import Depends, FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import JSONResponse

sys.path.insert(0, str(Path(__file__).parent))
from studio_system import IVA_DUE, SEED_CLIENTS, SEED_PERIODS, _business_day, _next_month  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("LEGACY_DB", ROOT / "data" / "legacy_erp.db"))

ISSUER = "legacy-erp-auth"
AUDIENCE = "legacy-erp-api"
TOKEN_TTL_S = 15 * 60

# Clave de firma de los JWT. En desarrollo hay un valor por defecto; en producción el IdP firma con
# una clave que vive en un gestor de secretos (ver doc PE5), nunca en el repo.
JWT_KEY = os.getenv("LEGACY_JWT_KEY", "dev-only-jwt-signing-key-change-me-0123456789")


def registered_clients() -> dict[str, dict]:
    """Clientes OAuth2 registrados y los scopes MÁXIMOS que cada uno puede pedir.

    Los secretos salen del entorno (valores por defecto solo para desarrollo local).
    """
    return {
        # El agente: lee y escribe, pero NO puede presentar DDJJ (permiso negado a propósito).
        "studio-agent": {"secret": os.getenv("LEGACY_AGENT_SECRET", "dev-only-agent-secret"),
                         "scopes": {"lectura", "escritura"}},
        # Un proceso nocturno de reportes: solo lectura.
        "studio-reports": {"secret": os.getenv("LEGACY_REPORTS_SECRET", "dev-only-reports-secret"),
                           "scopes": {"lectura"}},
        # La aplicación de escritorio de los socios (humanos): la única que puede presentar.
        "partner-desktop": {"secret": os.getenv("LEGACY_PARTNER_SECRET", "dev-only-partner-secret"),
                            "scopes": {"lectura", "escritura", "presentacion"}},
    }


SCHEMA = """
CREATE TABLE IF NOT EXISTS CUSTMST (            -- maestro de clientes
    CM_ID INTEGER PRIMARY KEY AUTOINCREMENT,
    CM_TAXID TEXT, CM_NAME TEXT, CM_COND TEXT, CM_ASSIGNED TEXT, CM_CSVPATH TEXT, CM_UPDATED TEXT
);
CREATE TABLE IF NOT EXISTS DUESCHED (           -- agenda de vencimientos
    DS_ID INTEGER PRIMARY KEY AUTOINCREMENT,
    DS_TAXID TEXT, DS_TAX TEXT, DS_PERIOD TEXT, DS_DUEDATE TEXT, DS_STATUS TEXT, DS_AMOUNT TEXT
);
CREATE TABLE IF NOT EXISTS PROJLOG (            -- proyecciones registradas
    PL_ID INTEGER PRIMARY KEY AUTOINCREMENT,
    PL_TAXID TEXT, PL_PERIOD TEXT, PL_TOTAL TEXT, PL_DETAIL TEXT, PL_REQBY TEXT, PL_APPBY TEXT, PL_CREATED TEXT
);
CREATE TABLE IF NOT EXISTS NOTICEQ (            -- cola de avisos a clientes
    NQ_ID INTEGER PRIMARY KEY AUTOINCREMENT,
    NQ_TAXID TEXT, NQ_PERIOD TEXT, NQ_MSG TEXT, NQ_TOTAL TEXT, NQ_REQBY TEXT, NQ_APPBY TEXT, NQ_CREATED TEXT
);
CREATE TABLE IF NOT EXISTS AUDITLOG (           -- bitácora: quién (agente) y en nombre de quién (usuario)
    AL_ID INTEGER PRIMARY KEY AUTOINCREMENT,
    AL_TS TEXT, AL_ACTION TEXT, AL_PARAMS TEXT, AL_CLIENT_ID TEXT, AL_ON_BEHALF_OF TEXT, AL_APPROVED_BY TEXT
);
"""

# ----------------------------------------------------------------- semilla --
# Los mismos clientes y vencimientos que el sistema simulado de la PE4, pero escritos "sucios".

DIRTY_CUSTOMERS = {
    "30777777771": ("30-77777777-1", "  FERRETERIA LOS LAPACHOS SRL ", "RI", "LUCIA", "data/sample/client_ri",
                    "15/10/2026"),
    "20111111112": ("20111111112", "diseño tafí (monotributista)", "Monotributo", " tomas",
                    "data/sample/client_monotributo", "20261001"),
    "30712345679": ("30 71234567 9", "Distribuidora Norte Grande S.A.", "R.I.", "Sofia", "NULL", ""),
}
TAX_SPELLINGS = {"IVA": ["I.V.A.", "iva", "IVA"], "IIBB": ["Ing. Brutos", "IIBB", "ingresos brutos"],
                 "TEM": ["T.E.M.", "tem", "TEM"], "MONOTRIBUTO": ["MONOT", "Monotributo"]}
STATUS_SPELLINGS = {"pendiente": ["P", "PEND", "pendiente", " Pendiente"], "presentada": ["PRES"]}
NULL_SPELLINGS = [None, "", "NULL", "-"]


def _legacy_period(period: str, i: int) -> str:
    year, month = period.split("-")
    return f"{month}/{year}" if i % 2 == 0 else f"{year}{month}"


def _legacy_date(iso: str, i: int) -> str:
    y, m, d = iso.split("-")
    return [f"{d}/{m}/{y}", f"{y}{m}{d}", iso][i % 3]


def legacy_amount(value: float) -> str:
    """1234.5 -> '1.234,50' (así guarda los montos el sistema viejo)."""
    text = f"{value:,.2f}"
    return text.replace(",", "X").replace(".", ",").replace("X", ".")


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path or os.getenv("LEGACY_DB", DB_PATH))
    fresh = not path.exists()
    con = sqlite3.connect(path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    if fresh:
        _seed(con)
    return con


def _seed(con: sqlite3.Connection) -> None:
    for cuit, *_ in SEED_CLIENTS:
        con.execute("INSERT INTO CUSTMST (CM_TAXID, CM_NAME, CM_COND, CM_ASSIGNED, CM_CSVPATH, CM_UPDATED) "
                    "VALUES (?, ?, ?, ?, ?, ?)", DIRTY_CUSTOMERS[cuit])
    i = 0
    for cuit, _name, regime, _aux, _dir in SEED_CLIENTS:
        dirty_cuit = DIRTY_CUSTOMERS[cuit][0]
        for period in SEED_PERIODS:
            year, month = map(int, period.split("-"))
            if regime == "monotributo":
                rows = [("MONOTRIBUTO", _business_day(dt.date(year, month, 20)).isoformat())]
            else:
                rows = [("IVA", IVA_DUE[period][int(cuit[-1])])]
            rows += [("IIBB", _next_month(period, 15)), ("TEM", _next_month(period, 10))]
            for tax, due in rows:
                presented = cuit == "30712345679" and tax == "TEM" and period == "2026-10"
                status = "PRES" if presented else STATUS_SPELLINGS["pendiente"][i % 4]
                spellings = TAX_SPELLINGS[tax]
                con.execute("INSERT INTO DUESCHED (DS_TAXID, DS_TAX, DS_PERIOD, DS_DUEDATE, DS_STATUS, DS_AMOUNT) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (dirty_cuit, spellings[i % len(spellings)], _legacy_period(period, i),
                             _legacy_date(due, i), status, NULL_SPELLINGS[i % 4]))
                i += 1
    # Una fila que el estudio no gestiona (impuesto de sellos, fecha imposible): el adaptador la descarta.
    con.execute("INSERT INTO DUESCHED (DS_TAXID, DS_TAX, DS_PERIOD, DS_DUEDATE, DS_STATUS, DS_AMOUNT) "
                "VALUES ('30-71234567-9', 'SELLOS', '11/2026', '31/02/2026', 'P', '0,00')")
    con.commit()


def reset_db(path: Path | str | None = None) -> None:
    path = Path(path or os.getenv("LEGACY_DB", DB_PATH))
    if path.exists():
        path.unlink()
    connect(path).close()


def _digits(text: str) -> str:
    return "".join(ch for ch in (text or "") if ch.isdigit())


def _period_matches(stored: str, wanted_mm_yyyy: str) -> bool:
    month, year = wanted_mm_yyyy.split("/")
    return stored in (f"{month}/{year}", f"{year}{month}", f"{year}-{month}")


# -------------------------------------------------------------------- API --

app = FastAPI(title="ERP legacy del estudio (simulado)", version="3.2-legacy")
_lock = threading.Lock()
_state = {"outage": False, "con": None}
_calls: dict[str, deque] = defaultdict(deque)


def db() -> sqlite3.Connection:
    if _state["con"] is None:
        _state["con"] = connect()
    return _state["con"]


def use_database(path: Path | str) -> None:
    """Cambia la base que usa la API (las pruebas y las corridas usan una base temporal)."""
    if _state["con"] is not None:
        _state["con"].close()
    _state["con"] = connect(path)


def set_outage(down: bool) -> None:
    _state["outage"] = down


@app.middleware("http")
async def outage_middleware(request: Request, call_next):
    if _state["outage"] and not request.url.path.startswith("/admin"):
        return JSONResponse({"RC": "98", "MSG": "SERVICIO NO DISPONIBLE"}, status_code=503)
    return await call_next(request)


def _oauth_error(status: int, error: str, description: str, scope: str = "") -> HTTPException:
    # Los encabezados HTTP son ASCII: se quitan las tildes de la descripción.
    ascii_desc = unicodedata.normalize("NFKD", description).encode("ascii", "ignore").decode()
    header = f'Bearer error="{error}", error_description="{ascii_desc}"'
    if scope:
        header += f', scope="{scope}"'
    return HTTPException(status, detail={"error": error, "error_description": description},
                         headers={"WWW-Authenticate": header})


@app.post("/token")
def token(grant_type: str = Form(...), client_id: str = Form(...), client_secret: str = Form(...),
          scope: str = Form("")) -> dict:
    """OAuth2 client credentials. Devuelve solo los scopes pedidos (mínimo privilegio por pedido)."""
    if grant_type != "client_credentials":
        raise HTTPException(400, detail={"error": "unsupported_grant_type"})
    client = registered_clients().get(client_id)
    if client is None or client["secret"] != client_secret:
        raise HTTPException(401, detail={"error": "invalid_client"})
    requested = set(scope.split()) if scope.strip() else {"lectura"}
    if not requested <= client["scopes"]:
        raise HTTPException(400, detail={"error": "invalid_scope",
                                         "error_description": f"{client_id} no puede pedir: "
                                                              f"{' '.join(sorted(requested - client['scopes']))}"})
    now = int(time.time())
    claims = {"iss": ISSUER, "aud": AUDIENCE, "sub": client_id, "scope": " ".join(sorted(requested)),
              "iat": now, "exp": now + TOKEN_TTL_S, "jti": uuid.uuid4().hex}
    return {"access_token": jwt.encode(claims, JWT_KEY, algorithm="HS256"), "token_type": "Bearer",
            "expires_in": TOKEN_TTL_S, "scope": claims["scope"]}


def _claims(authorization: Optional[str] = Header(None)) -> dict:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise _oauth_error(401, "invalid_token", "falta el token Bearer")
    try:
        claims = jwt.decode(authorization.split(" ", 1)[1], JWT_KEY, algorithms=["HS256"],
                            audience=AUDIENCE, issuer=ISSUER)
    except jwt.ExpiredSignatureError:
        raise _oauth_error(401, "invalid_token", "token vencido")
    except jwt.InvalidTokenError as err:
        raise _oauth_error(401, "invalid_token", f"token inválido: {type(err).__name__}")
    # Límite de pedidos por cliente (ventana deslizante de 60 s).
    window, now = _calls[claims["sub"]], time.time()
    while window and now - window[0] > 60:
        window.popleft()
    if len(window) >= int(os.getenv("LEGACY_RATE_LIMIT", "60")):
        raise HTTPException(429, detail={"RC": "97", "MSG": "DEMASIADOS PEDIDOS"}, headers={"Retry-After": "5"})
    window.append(now)
    return claims


def require(scope: str):
    def checker(claims: dict = Depends(_claims)) -> dict:
        if scope not in claims["scope"].split():
            raise _oauth_error(403, "insufficient_scope", f"hace falta el scope {scope}", scope)
        return claims
    return checker


def _audit(con, action: str, params: dict, claims: dict, on_behalf_of: str, approved_by: str = "") -> None:
    con.execute("INSERT INTO AUDITLOG (AL_TS, AL_ACTION, AL_PARAMS, AL_CLIENT_ID, AL_ON_BEHALF_OF, AL_APPROVED_BY) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), action,
                 json.dumps(params, ensure_ascii=False), claims["sub"], on_behalf_of, approved_by))


def _find_customer(con, taxid: str) -> Optional[sqlite3.Row]:
    for row in con.execute("SELECT * FROM CUSTMST").fetchall():
        if _digits(row["CM_TAXID"]) == _digits(taxid):
            return row
    return None


@app.get("/health")
def health() -> dict:
    return {"RC": "00", "MSG": "OK", "VERSION": app.version}


@app.get("/api/v1/customers")
def customers(_: dict = Depends(require("lectura"))) -> dict:
    rows = db().execute("SELECT * FROM CUSTMST ORDER BY CM_ID").fetchall()
    return {"RC": "00", "MSG": "OK", "DATA": [dict(r) for r in rows]}


@app.get("/api/v1/customers/{taxid}")
def customer(taxid: str, _: dict = Depends(require("lectura"))) -> dict:
    row = _find_customer(db(), taxid)
    if row is None:   # el legacy devuelve 200 con un código de error de negocio
        return {"RC": "10", "MSG": "CLIENTE INEXISTENTE", "DATA": None}
    return {"RC": "00", "MSG": "OK", "DATA": dict(row)}


@app.get("/api/v1/duedates")
def duedates(period: str, taxid: Optional[str] = None, _: dict = Depends(require("lectura"))) -> dict:
    """period en formato MM/AAAA (el único que acepta este sistema)."""
    if len(period) != 7 or period[2] != "/":
        return {"RC": "20", "MSG": "PERIODO INVALIDO (MM/AAAA)", "DATA": []}
    rows = [dict(r) for r in db().execute("SELECT * FROM DUESCHED ORDER BY DS_ID").fetchall()
            if _period_matches(r["DS_PERIOD"], period) and (taxid is None or _digits(r["DS_TAXID"]) == _digits(taxid))]
    return {"RC": "00", "MSG": "OK", "DATA": rows}


@app.get("/api/v1/projections")
def projections(taxid: str, period: str, _: dict = Depends(require("lectura"))) -> dict:
    rows = [dict(r) for r in db().execute("SELECT * FROM PROJLOG ORDER BY PL_ID DESC").fetchall()
            if _digits(r["PL_TAXID"]) == _digits(taxid) and _period_matches(r["PL_PERIOD"], period)]
    notices = [r for r in db().execute("SELECT NQ_TAXID, NQ_PERIOD FROM NOTICEQ").fetchall()
               if _digits(r["NQ_TAXID"]) == _digits(taxid) and _period_matches(r["NQ_PERIOD"], period)]
    return {"RC": "00", "MSG": "OK", "DATA": rows, "NOTICES": str(len(notices))}


@app.post("/api/v1/projections")
async def create_projection(request: Request, claims: dict = Depends(require("escritura")),
                            x_on_behalf_of: str = Header(""), x_approved_by: str = Header("")) -> dict:
    body = await request.json()
    with _lock:
        con = db()
        cust = _find_customer(con, body["TAXID"])
        if cust is None:
            return {"RC": "10", "MSG": "CLIENTE INEXISTENTE"}
        updated = 0
        for row in con.execute("SELECT * FROM DUESCHED").fetchall():
            if _digits(row["DS_TAXID"]) != _digits(body["TAXID"]) or not _period_matches(row["DS_PERIOD"], body["PERIOD"]):
                continue
            from legacy_adapter import normalize_tax   # import local: evita un ciclo
            tax = normalize_tax(row["DS_TAX"])
            if tax in body["TAXES"]:
                new_status = row["DS_STATUS"] if row["DS_STATUS"].strip().upper().startswith("PRES") else "PRY"
                con.execute("UPDATE DUESCHED SET DS_AMOUNT = ?, DS_STATUS = ? WHERE DS_ID = ?",
                            (legacy_amount(body["TAXES"][tax]), new_status, row["DS_ID"]))
                updated += 1
        if not updated:
            return {"RC": "30", "MSG": "SIN VENCIMIENTOS PARA EL PERIODO"}
        cur = con.execute("INSERT INTO PROJLOG (PL_TAXID, PL_PERIOD, PL_TOTAL, PL_DETAIL, PL_REQBY, PL_APPBY, "
                          "PL_CREATED) VALUES (?, ?, ?, ?, ?, ?, ?)",
                          (cust["CM_TAXID"], body["PERIOD"], legacy_amount(body["TOTAL"]),
                           json.dumps(body.get("DETAIL", {}), ensure_ascii=False), x_on_behalf_of.upper(),
                           x_approved_by.upper(), dt.datetime.now().strftime("%d/%m/%Y %H:%M")))
        _audit(con, "register_projection", {"TAXID": body["TAXID"], "PERIOD": body["PERIOD"]}, claims,
               x_on_behalf_of, x_approved_by)
        con.commit()
    return {"RC": "00", "MSG": "OK", "ID": str(cur.lastrowid)}


@app.post("/api/v1/notices")
async def create_notice(request: Request, claims: dict = Depends(require("escritura")),
                        x_on_behalf_of: str = Header(""), x_approved_by: str = Header("")) -> dict:
    body = await request.json()
    with _lock:
        con = db()
        if _find_customer(con, body["TAXID"]) is None:
            return {"RC": "10", "MSG": "CLIENTE INEXISTENTE"}
        cur = con.execute("INSERT INTO NOTICEQ (NQ_TAXID, NQ_PERIOD, NQ_MSG, NQ_TOTAL, NQ_REQBY, NQ_APPBY, NQ_CREATED) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?)",
                          (body["TAXID"], body["PERIOD"], body["MSG"], legacy_amount(body["TOTAL"]),
                           x_on_behalf_of, x_approved_by, dt.datetime.now().strftime("%Y%m%d%H%M")))
        _audit(con, "send_projection_to_client", {"TAXID": body["TAXID"], "PERIOD": body["PERIOD"]}, claims,
               x_on_behalf_of, x_approved_by)
        con.commit()
    return {"RC": "00", "MSG": "OK", "ID": str(cur.lastrowid)}


@app.post("/api/v1/duedates/{ds_id}/file")
def file_return(ds_id: int, claims: dict = Depends(require("presentacion"))) -> dict:
    """Marca una DDJJ como presentada. Solo la app de los socios tiene el scope `presentacion`."""
    with _lock:
        con = db()
        con.execute("UPDATE DUESCHED SET DS_STATUS = 'PRES' WHERE DS_ID = ?", (ds_id,))
        _audit(con, "file_return", {"DS_ID": ds_id}, claims, claims["sub"])
        con.commit()
    return {"RC": "00", "MSG": "OK"}


@app.post("/admin/outage")
def admin_outage(down: bool = True) -> dict:
    """Solo para demos y pruebas: simula que el sistema se cae (503) o vuelve."""
    if os.getenv("LEGACY_ENABLE_ADMIN") != "1":
        raise HTTPException(404)
    set_outage(down)
    return {"outage": down}


def main() -> None:
    import uvicorn
    parser = argparse.ArgumentParser(description="ERP legacy simulado (FastAPI)")
    parser.add_argument("--port", type=int, default=8070)
    parser.add_argument("--reset", action="store_true", help="recrea la base con los datos sucios de ejemplo")
    args = parser.parse_args()
    if args.reset:
        reset_db()
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
