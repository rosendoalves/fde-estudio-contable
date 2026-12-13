"""Webhook de entrada (PE5): verifica, encola y procesa en segundo plano.

POST /webhook, en este orden (nunca se parsea el JSON antes de validar la firma):
  1. Lee los bytes crudos del cuerpo y los encabezados X-Webhook-Timestamp y X-Hub-Signature-256.
  2. Si falta alguno, o el timestamp tiene más de 5 minutos (o está más de 5 minutos en el futuro) -> 401.
  3. Calcula HMAC-SHA256(secreto, timestamp + "." + cuerpo) y compara en tiempo constante -> 401 si no coincide.
  4. Valida el formato WhatsApp Business con Pydantic -> 400 si no es válido.
  5. Por cada mensaje de texto, usa su id (wamid) como event_id: INSERT OR IGNORE en la tabla de eventos.
     Si ya existía, es un reintento del emisor: se responde 200 pero NO se vuelve a encolar.
  6. Encola los eventos nuevos y responde 200 enseguida (el agente tarda segundos; el emisor espera ~ms).
Un hilo trabajador toma los eventos de la cola, los pasa por el agente y contesta por el canal,
actualizando el estado del evento (queued -> processing -> done | failed).

GET /webhook responde el desafío de verificación de Meta (hub.mode / hub.verify_token / hub.challenge).
GET /events lista los eventos y su estado (para la demo).

Uso:
    python src/webhook_app.py --port 8072        # con el agente real (necesita ANTHROPIC_API_KEY)
"""
from __future__ import annotations

import argparse
import datetime as dt
import hmac
import os
import queue
import sqlite3
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).parent))
from whatsapp_channel import WAWebhook, sign  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
MAX_AGE_S = 300

EVENTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS webhook_events (
    event_id TEXT PRIMARY KEY,
    received_at TEXT NOT NULL,
    sender TEXT NOT NULL,
    text TEXT NOT NULL,
    status TEXT NOT NULL,          -- queued | processing | done | failed
    attempts INTEGER NOT NULL DEFAULT 0,
    reply TEXT,
    error TEXT,
    processed_at TEXT
);
"""


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds")


class EventStore:
    """Registro de eventos en SQLite: da la idempotencia (event_id único) y el estado de cada uno."""

    def __init__(self, path: Path | str):
        self.con = sqlite3.connect(str(path), check_same_thread=False)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(EVENTS_SCHEMA)
        self.lock = threading.Lock()

    def add_if_new(self, event_id: str, sender: str, text: str) -> bool:
        with self.lock:
            cur = self.con.execute("INSERT OR IGNORE INTO webhook_events (event_id, received_at, sender, text, status) "
                                   "VALUES (?, ?, ?, ?, 'queued')", (event_id, _now(), sender, text))
            self.con.commit()
            return cur.rowcount == 1

    def update(self, event_id: str, **fields) -> None:
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self.lock:
            self.con.execute(f"UPDATE webhook_events SET {sets} WHERE event_id = ?", (*fields.values(), event_id))
            self.con.commit()

    def all(self) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.con.execute("SELECT * FROM webhook_events ORDER BY received_at")]

    def get(self, event_id: str) -> Optional[dict]:
        with self.lock:
            row = self.con.execute("SELECT * FROM webhook_events WHERE event_id = ?", (event_id,)).fetchone()
            return dict(row) if row else None


Processor = Callable[[dict], dict]   # recibe {"event_id", "from", "text"} y devuelve {"reply": ...}


def create_app(processor: Processor, db_path: Path | str, secret: Optional[str] = None,
               verify_token: Optional[str] = None, max_age_s: int = MAX_AGE_S) -> FastAPI:
    secret = secret or os.getenv("WEBHOOK_SECRET", "dev-only-webhook-secret")
    verify_token = verify_token or os.getenv("WEBHOOK_VERIFY_TOKEN", "dev-only-verify-token")
    store = EventStore(db_path)
    events: "queue.Queue[Optional[dict]]" = queue.Queue()

    def worker() -> None:
        while True:
            event = events.get()
            if event is None:          # señal de apagado
                break
            store.update(event["event_id"], status="processing", attempts=1)
            try:
                result = processor(event)
                store.update(event["event_id"], status="done", reply=result.get("reply", ""),
                             processed_at=_now())
            except Exception as err:   # un evento que falla no detiene al trabajador
                store.update(event["event_id"], status="failed", error=f"{type(err).__name__}: {err}"[:500],
                             processed_at=_now())
            finally:
                events.task_done()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        thread = threading.Thread(target=worker, name="webhook-worker", daemon=True)
        thread.start()
        yield
        events.put(None)
        thread.join(timeout=5)

    app = FastAPI(title="Webhook del estudio (canal WhatsApp)", lifespan=lifespan)
    app.state.store, app.state.queue = store, events

    @app.get("/webhook")
    def verify(mode: str = Query("", alias="hub.mode"), token: str = Query("", alias="hub.verify_token"),
               challenge: str = Query("", alias="hub.challenge")):
        if mode == "subscribe" and hmac.compare_digest(token, verify_token):
            return PlainTextResponse(challenge)
        raise HTTPException(403, "token de verificación inválido")

    @app.post("/webhook")
    async def receive(request: Request) -> dict:
        started = time.perf_counter()
        body = await request.body()                       # bytes crudos: la firma se calcula sobre esto
        ts = request.headers.get("X-Webhook-Timestamp", "")
        signature = request.headers.get("X-Hub-Signature-256", "")
        if not ts.isdigit() or not signature:
            raise HTTPException(401, "faltan la firma o el timestamp")
        if abs(time.time() - int(ts)) > max_age_s:
            raise HTTPException(401, "evento vencido (más de 5 minutos)")
        if not hmac.compare_digest(sign(secret, ts, body), signature):
            raise HTTPException(401, "firma HMAC inválida")
        try:
            payload = WAWebhook.model_validate_json(body)  # recién ahora se parsea
        except ValidationError as err:
            raise HTTPException(400, f"formato no reconocido: {err.errors()[0]['msg']}")
        queued, duplicates = [], []
        for msg in payload.text_messages():
            if store.add_if_new(msg.id, msg.from_, msg.text.body):
                events.put({"event_id": msg.id, "from": msg.from_, "text": msg.text.body})
                queued.append(msg.id)
            else:
                duplicates.append(msg.id)
        return {"status": "accepted", "queued": queued, "duplicates": duplicates,
                "elapsed_ms": round((time.perf_counter() - started) * 1000, 1)}

    @app.get("/events")
    def list_events() -> list[dict]:
        return store.all()

    return app


def main() -> None:
    import uvicorn

    from whatsapp_channel import agent_runner, handle_event
    parser = argparse.ArgumentParser(description="Webhook de entrada del canal WhatsApp")
    parser.add_argument("--port", type=int, default=8072)
    parser.add_argument("--model", default=None)
    args = parser.parse_args()
    run = agent_runner(args.model)
    app = create_app(lambda e: handle_event(e, run), ROOT / "data" / "webhook_events.sqlite")
    uvicorn.run(app, host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
