"""Canal de mensajería (PE5): mensajes con el formato de WhatsApp Business Cloud API.

- Modelos Pydantic del webhook entrante (objeto "whatsapp_business_account" -> entry -> changes ->
  value -> messages), tal como los documenta Meta. Solo se procesan mensajes de texto.
- Firma: HMAC-SHA256 sobre "<timestamp>.<cuerpo crudo>" con el secreto compartido, en el encabezado
  X-Hub-Signature-256 ("sha256=<hex>"), más X-Webhook-Timestamp para rechazar eventos viejos.
  (Meta firma solo el cuerpo; acá se agrega el timestamp a la firma, como pide la consigna, para
  que un atacante no pueda reenviar un evento viejo cambiándole el encabezado.)
- Directorio de teléfonos -> usuario del estudio (data/channel_users.json, números ficticios).
- send_text(): POST /{version}/{phone_number_id}/messages con el cuerpo de la Cloud API. En desarrollo
  WHATSAPP_API_BASE apunta al servidor de prueba src/mock_whatsapp.py: no hace falta una cuenta real.
- handle_event(): pasa el mensaje por el agente (mismo grafo de la PE4, thread_id = "wa-<teléfono>") y
  contesta por el canal.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from pathlib import Path
from typing import Callable, Literal, Optional

import httpx
from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parent.parent
CHANNEL_USERS = ROOT / "data" / "channel_users.json"
GRAPH_VERSION = "v21.0"


# ------------------------------------------------------- formato WhatsApp --

class _WA(BaseModel):
    model_config = ConfigDict(extra="ignore")


class WAText(_WA):
    body: str = Field(min_length=1, max_length=4096)


class WAMessage(_WA):
    from_: str = Field(alias="from", pattern=r"^\d{8,15}$")
    id: str = Field(min_length=5)                 # wamid...: se usa como event_id (idempotencia)
    timestamp: str
    type: str
    text: Optional[WAText] = None


class WAContact(_WA):
    wa_id: str
    profile: dict = {}


class WAValue(_WA):
    messaging_product: Literal["whatsapp"]
    metadata: dict
    contacts: list[WAContact] = []
    messages: list[WAMessage] = []
    statuses: list[dict] = []                     # acuses de entrega/lectura: se ignoran


class WAChange(_WA):
    field: str
    value: WAValue


class WAEntry(_WA):
    id: str
    changes: list[WAChange]


class WAWebhook(_WA):
    object: Literal["whatsapp_business_account"]
    entry: list[WAEntry]

    def text_messages(self) -> list[WAMessage]:
        return [m for e in self.entry for c in e.changes for m in c.value.messages
                if m.type == "text" and m.text is not None]


def sample_payload(wa_id: str, body: str, message_id: str, ts: Optional[int] = None,
                   phone_number_id: str = "100000000000001") -> dict:
    """Un mensaje de texto entrante con el formato de la documentación de WhatsApp Business."""
    return {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": "200000000000002",
            "changes": [{
                "field": "messages",
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"display_phone_number": "5493810000000", "phone_number_id": phone_number_id},
                    "contacts": [{"profile": {"name": "Usuario de prueba"}, "wa_id": wa_id}],
                    "messages": [{"from": wa_id, "id": message_id, "timestamp": str(ts or int(time.time())),
                                  "type": "text", "text": {"body": body}}],
                },
            }],
        }],
    }


# ------------------------------------------------------------------ firma --

def sign(secret: str, timestamp: str, body: bytes) -> str:
    digest = hmac.new(secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def signed_headers(secret: str, body: bytes, ts: Optional[int] = None) -> dict:
    timestamp = str(ts or int(time.time()))
    return {"Content-Type": "application/json", "X-Webhook-Timestamp": timestamp,
            "X-Hub-Signature-256": sign(secret, timestamp, body)}


# ---------------------------------------------------------------- usuarios --

def channel_users() -> dict[str, str]:
    return json.loads(CHANNEL_USERS.read_text(encoding="utf-8"))


# ------------------------------------------------------------------- envío --

def send_text(to: str, body: str, *, base_url: Optional[str] = None, phone_number_id: Optional[str] = None,
              token: Optional[str] = None, transport: Optional[httpx.BaseTransport] = None,
              attempts: int = 3) -> dict:
    """Envía un texto con la Cloud API (o con el servidor de prueba en desarrollo)."""
    base_url = base_url or os.getenv("WHATSAPP_API_BASE", "http://127.0.0.1:8071")
    phone_number_id = phone_number_id or os.getenv("WHATSAPP_PHONE_NUMBER_ID", "100000000000001")
    token = token or os.getenv("WHATSAPP_TOKEN", "dev-only-whatsapp-token")
    payload = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "type": "text",
               "text": {"preview_url": False, "body": body[:4096]}}
    last = ""
    with httpx.Client(base_url=base_url, transport=transport, timeout=5) as http:
        for attempt in range(1, attempts + 1):
            try:
                resp = http.post(f"/{GRAPH_VERSION}/{phone_number_id}/messages", json=payload,
                                 headers={"Authorization": f"Bearer {token}"})
                if resp.status_code < 500:
                    resp.raise_for_status()
                    return resp.json()
                last = f"HTTP {resp.status_code}"
            except httpx.TransportError as err:
                last = type(err).__name__
            time.sleep(0.3 * attempt)
    raise RuntimeError(f"No se pudo enviar el WhatsApp a {to} ({last})")


# ------------------------------------------------------- procesamiento --

AgentRunner = Callable[[str, str, str], dict]   # (user_id, thread_id, texto) -> resumen de run_until_pause


def agent_runner(model: Optional[str] = None) -> AgentRunner:
    """Arma el runner real: el grafo de la PE4 con su checkpointer en SQLite."""
    from agent import MODEL, build_graph, new_turn, open_checkpointer, run_until_pause

    graph = build_graph(checkpointer=open_checkpointer(), model=model or MODEL)

    def run(user_id: str, thread_id: str, text: str) -> dict:
        return run_until_pause(graph, new_turn(text, user_id), thread_id, printer=lambda _l: None)

    return run


def reply_for(info: dict, thread_id: str) -> str:
    if info.get("interrupted"):
        actions = ", ".join(a["tool"] for a in info["interrupt"]["actions"])
        return (f"Tu pedido ({actions}) quedó pendiente de aprobación de un socio. Te aviso por acá cuando "
                f"se resuelva. Referencia: {thread_id}.")
    return to_whatsapp_format(info.get("final_answer") or "No tengo una respuesta para eso.")


def to_whatsapp_format(text: str) -> str:
    """WhatsApp marca la negrita con un asterisco (*texto*), no con dos como Markdown."""
    return text.replace("**", "*")


def handle_event(event: dict, run_agent: AgentRunner, send: Callable[[str, str], dict] = send_text) -> dict:
    """Procesa un mensaje ya verificado y desencolado. Devuelve qué se contestó."""
    wa_id, text = event["from"], event["text"]
    user_id = channel_users().get(wa_id)
    if user_id is None:
        reply, info = ("Este número no está habilitado para consultar al estudio. Pedile acceso a un socio.",
                       {"outcome": "unknown_sender"})
    else:
        thread_id = f"wa-{wa_id}"
        info = run_agent(user_id, thread_id, text)
        reply = reply_for(info, thread_id)
    sent = send(wa_id, reply)
    return {"user": user_id, "reply": reply, "outcome": info.get("outcome", ""),
            "interrupted": info.get("interrupted", False), "sent_id": sent.get("messages", [{}])[0].get("id")}
