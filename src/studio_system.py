"""Sistema del estudio SIMULADO (PE4): una base SQLite con datos ficticios.

Hace de "sistema del cliente" sobre el que actúa el agente a través del servidor MCP
(src/mcp_server.py). En la PE5 se reemplaza por la integración real sin cambiar el
contrato del servidor MCP, por eso toda la lógica de negocio vive acá y el servidor
solo expone estas funciones como herramientas.

Tablas:
  clients        clientes del estudio (CUIT, razón social, régimen, auxiliar asignado)
  obligations    vencimientos por cliente, impuesto y período, con estado y monto proyectado
  projections    proyecciones registradas (aprobadas por un socio)
  client_notices bandeja de salida simulada: avisos enviados al cliente (aprobados por un socio)
  audit_log      bitácora de cada escritura (quién pidió, quién aprobó, con qué parámetros)

Los montos los calcula el código (reference.compute sobre los CSV de ARCA), nunca el modelo.

Uso:
    python src/studio_system.py seed --reset      # crea/recrea data/studio_system.db
    python src/studio_system.py show              # imprime el contenido de las tablas
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).parent))
from arca_csv import load_client  # noqa: E402
from contract import EngineInput  # noqa: E402
from reference import compute  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.getenv("STUDIO_DB", ROOT / "data" / "studio_system.db"))
USERS_FILE = ROOT / "data" / "users.json"

OBLIGATION_STATUSES = ("pendiente", "proyectada", "presentada")

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
    cuit TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    regime TEXT NOT NULL CHECK (regime IN ('monotributo', 'responsable_inscripto')),
    assigned_to TEXT NOT NULL,
    sample_dir TEXT              -- carpeta con los CSV de ARCA (NULL = todavía no se descargaron)
);
CREATE TABLE IF NOT EXISTS obligations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cuit TEXT NOT NULL REFERENCES clients(cuit),
    tax TEXT NOT NULL CHECK (tax IN ('IVA', 'IIBB', 'TEM', 'MONOTRIBUTO')),
    period TEXT NOT NULL,
    due_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pendiente',
    projected_amount REAL,
    UNIQUE (cuit, tax, period)
);
CREATE TABLE IF NOT EXISTS projections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cuit TEXT NOT NULL REFERENCES clients(cuit),
    period TEXT NOT NULL,
    total_due REAL NOT NULL,
    detail_json TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    approved_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS client_notices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cuit TEXT NOT NULL REFERENCES clients(cuit),
    period TEXT NOT NULL,
    message TEXT NOT NULL,
    total_due REAL NOT NULL,
    requested_by TEXT NOT NULL,
    approved_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    action TEXT NOT NULL,
    params_json TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    approved_by TEXT NOT NULL
);
"""

# Clientes ficticios: los mismos de los legajos de knowledge_base/clients/.
SEED_CLIENTS = [
    ("30777777771", "Ferretería Los Lapachos SRL", "responsable_inscripto", "lucia", "data/sample/client_ri"),
    ("20111111112", "Diseño Tafí (monotributista)", "monotributo", "tomas", "data/sample/client_monotributo"),
    ("30712345679", "Distribuidora Norte Grande SA", "responsable_inscripto", "sofia", None),
]

# Calendario ficticio de knowledge_base/procedures/due_dates_2026.md (IVA por terminación de CUIT).
IVA_DUE = {
    "2026-10": {0: "2026-11-18", 1: "2026-11-18", 2: "2026-11-19", 3: "2026-11-19", 4: "2026-11-20",
                5: "2026-11-20", 6: "2026-11-23", 7: "2026-11-23", 8: "2026-11-24", 9: "2026-11-24"},
    "2026-11": {0: "2026-12-18", 1: "2026-12-18", 2: "2026-12-21", 3: "2026-12-21", 4: "2026-12-22",
                5: "2026-12-22", 6: "2026-12-23", 7: "2026-12-23", 8: "2026-12-24", 9: "2026-12-24"},
}
SEED_PERIODS = ("2026-10", "2026-11")


class StudioError(ValueError):
    """Error de negocio: se devuelve al agente como resultado de la herramienta (no rompe el servidor)."""


# ------------------------------------------------------------------ helpers --

def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _business_day(day: dt.date) -> dt.date:
    while day.weekday() >= 5:      # sábado o domingo -> día hábil siguiente
        day += dt.timedelta(days=1)
    return day


def _next_month(period: str, day: int) -> str:
    year, month = map(int, period.split("-"))
    year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return _business_day(dt.date(year, month, day)).isoformat()


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path or DB_PATH)
    fresh = not path.exists()
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    if fresh:
        _seed(con)
    return con


def _seed(con: sqlite3.Connection) -> None:
    con.executemany("INSERT OR IGNORE INTO clients VALUES (?, ?, ?, ?, ?)", SEED_CLIENTS)
    for cuit, _name, regime, _aux, _dir in SEED_CLIENTS:
        for period in SEED_PERIODS:
            year, month = map(int, period.split("-"))
            if regime == "monotributo":
                rows = [("MONOTRIBUTO", _business_day(dt.date(year, month, 20)).isoformat())]
            else:
                rows = [("IVA", IVA_DUE[period][int(cuit[-1])])]
            rows += [("IIBB", _next_month(period, 15)), ("TEM", _next_month(period, 10))]
            con.executemany(
                "INSERT OR IGNORE INTO obligations (cuit, tax, period, due_date) VALUES (?, ?, ?, ?)",
                [(cuit, tax, period, due) for tax, due in rows])
    # Un caso ya avanzado para que las consultas tengan variedad: Norte Grande ya presentó el TEM de octubre.
    con.execute("UPDATE obligations SET status = 'presentada' WHERE cuit = '30712345679' "
                "AND tax = 'TEM' AND period = '2026-10'")
    con.commit()


def reset(path: Path | str | None = None) -> None:
    path = Path(path or DB_PATH)
    if path.exists():
        path.unlink()
    connect(path).close()


def _users() -> dict[str, dict]:
    return {u["id"]: u for u in json.loads(USERS_FILE.read_text(encoding="utf-8"))}


def _client(con: sqlite3.Connection, cuit: str) -> sqlite3.Row:
    row = con.execute("SELECT * FROM clients WHERE cuit = ?", (cuit,)).fetchone()
    if row is None:
        raise StudioError(f"No existe un cliente con CUIT {cuit} en el sistema del estudio.")
    return row


def _check_partner(user_id: str) -> None:
    user = _users().get(user_id)
    if user is None:
        raise StudioError(f"Usuario desconocido: {user_id}.")
    if user["role"] != "socio":
        raise StudioError(f"{user['name']} no es socio: solo un socio puede aprobar esta acción.")


def _check_user(user_id: str) -> None:
    if user_id not in _users():
        raise StudioError(f"Usuario desconocido: {user_id}.")


def _audit(con, action: str, params: dict, requested_by: str, approved_by: str) -> None:
    con.execute("INSERT INTO audit_log (ts, action, params_json, requested_by, approved_by) VALUES (?, ?, ?, ?, ?)",
                (_now(), action, json.dumps(params, ensure_ascii=False), requested_by, approved_by))


# ------------------------------------------------------------- read actions --

def list_clients(con: Optional[sqlite3.Connection] = None) -> list[dict]:
    con = con or connect()
    rows = con.execute("SELECT cuit, name, regime, assigned_to, sample_dir IS NOT NULL AS has_arca_csv "
                       "FROM clients ORDER BY name").fetchall()
    return [dict(r) | {"has_arca_csv": bool(r["has_arca_csv"])} for r in rows]


def get_client_status(cuit: str, period: str, con: Optional[sqlite3.Connection] = None) -> dict:
    con = con or connect()
    client = _client(con, cuit)
    obligations = con.execute("SELECT tax, due_date, status, projected_amount FROM obligations "
                              "WHERE cuit = ? AND period = ? ORDER BY due_date", (cuit, period)).fetchall()
    projection = con.execute("SELECT total_due, approved_by, created_at FROM projections WHERE cuit = ? "
                             "AND period = ? ORDER BY id DESC LIMIT 1", (cuit, period)).fetchone()
    notices = con.execute("SELECT COUNT(*) FROM client_notices WHERE cuit = ? AND period = ?",
                          (cuit, period)).fetchone()[0]
    return {
        "client": {"cuit": cuit, "name": client["name"], "regime": client["regime"],
                   "assigned_to": client["assigned_to"], "has_arca_csv": client["sample_dir"] is not None},
        "period": period,
        "obligations": [dict(o) for o in obligations],
        "registered_projection": dict(projection) if projection else None,
        "notices_sent_to_client": notices,
    }


def list_due_obligations(period: str, status: Optional[str] = None,
                         con: Optional[sqlite3.Connection] = None) -> list[dict]:
    con = con or connect()
    sql = ("SELECT o.cuit, c.name, o.tax, o.due_date, o.status, o.projected_amount FROM obligations o "
           "JOIN clients c ON c.cuit = o.cuit WHERE o.period = ?")
    args: list = [period]
    if status:
        sql += " AND o.status = ?"
        args.append(status)
    return [dict(r) for r in con.execute(sql + " ORDER BY o.due_date, c.name", args).fetchall()]


def preview_projection(cuit: str, period: str, con: Optional[sqlite3.Connection] = None) -> dict:
    """Cálculo determinístico (reference.compute) sobre los CSV de ARCA del cliente. No guarda nada."""
    con = con or connect()
    client = _client(con, cuit)
    if client["sample_dir"] is None:
        raise StudioError(f"{client['name']} todavía no tiene los CSV de ARCA descargados: "
                          "no se puede proyectar. Pedile al auxiliar asignado que los descargue.")
    data = load_client(ROOT / client["sample_dir"])
    entrada = EngineInput(**data, query="proyeccion para el agente", period=period)
    result = compute(entrada)
    return {"cuit": cuit, "name": client["name"], "regime": client["regime"], "period": period, **result}


# ------------------------------------------------------------ write actions --

def register_projection(cuit: str, period: str, requested_by: str, approved_by: str,
                        con: Optional[sqlite3.Connection] = None) -> dict:
    """Registra la proyección del período (aprobada por un socio) y actualiza los vencimientos."""
    con = con or connect()
    _check_user(requested_by)
    _check_partner(approved_by)
    projection = preview_projection(cuit, period, con)
    taxes = projection["taxes"]
    found = con.execute("SELECT COUNT(*) FROM obligations WHERE cuit = ? AND period = ?", (cuit, period)).fetchone()[0]
    if not found:
        raise StudioError(f"No hay vencimientos cargados para {cuit} en {period}.")
    for tax, amount in taxes.items():
        con.execute("UPDATE obligations SET projected_amount = ?, status = CASE WHEN status = 'pendiente' "
                    "THEN 'proyectada' ELSE status END WHERE cuit = ? AND period = ? AND tax = ?",
                    (amount, cuit, period, tax))
    cur = con.execute("INSERT INTO projections (cuit, period, total_due, detail_json, requested_by, approved_by, "
                      "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (cuit, period, projection["total"], json.dumps(projection, ensure_ascii=False),
                       requested_by, approved_by, _now()))
    _audit(con, "register_projection", {"client_cuit": cuit, "period": period}, requested_by, approved_by)
    con.commit()
    return {"projection_id": cur.lastrowid, "status": "registrada", "total_due": projection["total"],
            "taxes": taxes, "approved_by": approved_by}


def send_projection_to_client(cuit: str, period: str, message: str, requested_by: str, approved_by: str,
                              con: Optional[sqlite3.Connection] = None) -> dict:
    """Deja en la bandeja de salida (simulada) el aviso al cliente con la proyección registrada."""
    con = con or connect()
    _check_user(requested_by)
    _check_partner(approved_by)
    client = _client(con, cuit)
    projection = con.execute("SELECT total_due FROM projections WHERE cuit = ? AND period = ? ORDER BY id DESC "
                             "LIMIT 1", (cuit, period)).fetchone()
    if projection is None:
        raise StudioError(f"No hay una proyección registrada para {client['name']} en {period}: "
                          "primero hay que registrarla (register_projection).")
    cur = con.execute("INSERT INTO client_notices (cuit, period, message, total_due, requested_by, approved_by, "
                      "created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (cuit, period, message, projection["total_due"], requested_by, approved_by, _now()))
    _audit(con, "send_projection_to_client", {"client_cuit": cuit, "period": period, "message": message},
           requested_by, approved_by)
    con.commit()
    return {"notice_id": cur.lastrowid, "status": "enviado (simulado)", "to": client["name"],
            "total_due": projection["total_due"], "approved_by": approved_by}


# -------------------------------------------------------------------- CLI --

def main() -> None:
    parser = argparse.ArgumentParser(description="Sistema simulado del estudio (SQLite)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("seed")
    s.add_argument("--reset", action="store_true", help="borra la base y la vuelve a crear")
    sub.add_parser("show")
    args = parser.parse_args()
    if args.cmd == "seed":
        if args.reset:
            reset()
        connect().close()
        print(f"Base lista: {DB_PATH}")
    else:
        con = connect()
        for table in ("clients", "obligations", "projections", "client_notices", "audit_log"):
            rows = con.execute(f"SELECT * FROM {table}").fetchall()
            print(f"\n## {table} ({len(rows)} filas)")
            for r in rows:
                print("  ", dict(r))


if __name__ == "__main__":
    main()
