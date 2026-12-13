"""Servidor de prueba de la WhatsApp Business Cloud API (PE5).

Imita POST /{version}/{phone_number_id}/messages: valida el token Bearer y el cuerpo, guarda el mensaje
en memoria y contesta como la Cloud API ({"messaging_product", "contacts", "messages": [{"id": "wamid..."}]}).
GET /sent devuelve lo enviado (para la demo y las pruebas). En desarrollo no hace falta una cuenta real.

Uso:
    python src/mock_whatsapp.py --port 8071
"""
from __future__ import annotations

import argparse
import os
import uuid

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

app = FastAPI(title="WhatsApp Cloud API (servidor de prueba)")
SENT: list[dict] = []


class _Text(BaseModel):
    body: str = Field(min_length=1, max_length=4096)
    preview_url: bool = False


class OutgoingMessage(BaseModel):
    messaging_product: str = Field(pattern="^whatsapp$")
    recipient_type: str = "individual"
    to: str = Field(pattern=r"^\d{8,15}$")
    type: str = Field(pattern="^text$")
    text: _Text


@app.post("/{version}/{phone_number_id}/messages")
def send(version: str, phone_number_id: str, msg: OutgoingMessage, authorization: str = Header("")) -> dict:
    if authorization != f"Bearer {os.getenv('WHATSAPP_TOKEN', 'dev-only-whatsapp-token')}":
        raise HTTPException(401, {"error": {"message": "Invalid OAuth access token", "code": 190}})
    wamid = f"wamid.MOCK{uuid.uuid4().hex[:16].upper()}"
    SENT.append({"id": wamid, "phone_number_id": phone_number_id, "version": version, **msg.model_dump()})
    return {"messaging_product": "whatsapp", "contacts": [{"input": msg.to, "wa_id": msg.to}],
            "messages": [{"id": wamid}]}


@app.get("/sent")
def sent() -> list[dict]:
    return SENT


def main() -> None:
    import uvicorn
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8071)
    uvicorn.run(app, host="127.0.0.1", port=parser.parse_args().port)


if __name__ == "__main__":
    main()
