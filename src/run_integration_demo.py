"""Demo de la PE5 de punta a punta, con salida para la evidencia del PDF.

Levanta en hilos de este proceso: el ERP legacy (OAuth2), el servidor de prueba de WhatsApp y el
webhook con su cola y el agente real. Después muestra, en orden:
  1. Permisos mínimos: token de lectura, escritura con token de lectura (403), scope negado (400).
  2. Datos sucios: filas crudas del legacy -> modelos limpios del adaptador (y una fila descartada).
  3. Servidor MCP: mismo contrato, ahora sobre el legacy.
  4. Webhook: firma inválida (401), evento vencido (401), evento válido (200 rápido), repetido (una vez).
  5. Canal: el mensaje de WhatsApp pasa por el agente y la respuesta llega al servidor de prueba.
  6. Sistema caído: reintentos con tope y mensaje al usuario.
Guarda todo en results/pe5_integration_demo_<fecha>.md.

Uso:
    export ANTHROPIC_API_KEY=...        # el paso 5 usa el modelo real
    python src/run_integration_demo.py [--model claude-haiku-5-5]
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import os
import sys
import tempfile
import time
from pathlib import Path

RUN_DIR = Path(tempfile.mkdtemp(prefix="pe5_demo_"))
os.environ["LEGACY_DB"] = str(RUN_DIR / "legacy_erp.db")
os.environ["STUDIO_BACKEND"] = "legacy"
os.environ["AGENT_CHECKPOINT_DB"] = str(RUN_DIR / "checkpoints.sqlite")
os.environ.setdefault("WEBHOOK_SECRET", "dev-only-webhook-secret")

sys.path.insert(0, str(Path(__file__).parent))
import httpx  # noqa: E402

import legacy_adapter as A  # noqa: E402
import legacy_erp  # noqa: E402
import mock_whatsapp  # noqa: E402
from legacy_client import LegacyClient, LegacyUnavailable  # noqa: E402
from local_services import ServerThread  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LAPACHOS = "30777777771"
LINES: list[str] = []


def log(text: str = "") -> None:
    print(text)
    LINES.append(text)


def section(title: str) -> None:
    log(f"\n## {title}\n")


def show(resp: httpx.Response, what: str) -> None:
    body = resp.text if len(resp.text) < 260 else resp.text[:257] + "..."
    log(f"{what} -> HTTP {resp.status_code} {body}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default=os.getenv("MODEL", "claude-opus-5-5"))
    args = parser.parse_args()
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    log(f"# Demo de integración PE5 · modelo {args.model} · {stamp}")
    log("```")

    legacy = ServerThread(legacy_erp.app).start()
    os.environ["LEGACY_BASE_URL"] = legacy.url
    wa = ServerThread(mock_whatsapp.app).start()
    os.environ["WHATSAPP_API_BASE"] = wa.url
    log(f"ERP legacy en {legacy.url} · WhatsApp de prueba en {wa.url}")
    http = httpx.Client(base_url=legacy.url)

    # ------------------------------------------------------------ 1
    section("1. OAuth2 client credentials y scopes mínimos")

    def tok(scope, client_id="studio-agent", secret="dev-only-agent-secret"):
        return http.post("/token", data={"grant_type": "client_credentials", "client_id": client_id,
                                          "client_secret": secret, "scope": scope})
    read = tok("lectura")
    log(f"POST /token scope=lectura -> HTTP {read.status_code} scope={read.json()['scope']} "
        f"expires_in={read.json()['expires_in']} s")
    import jwt
    claims = jwt.decode(read.json()["access_token"], options={"verify_signature": False})
    log(f"  claims del JWT: { {k: claims[k] for k in ('iss', 'aud', 'sub', 'scope')} }")
    bearer = {"Authorization": f"Bearer {read.json()['access_token']}"}
    show(http.get("/api/v1/customers", headers=bearer), "GET /api/v1/customers con token de lectura")
    resp = http.post("/api/v1/projections", headers=bearer, json={"TAXID": LAPACHOS, "PERIOD": "10/2026",
                                                                    "TOTAL": 1, "TAXES": {"IVA": 1}})
    log(f"POST /api/v1/projections con token de LECTURA -> HTTP {resp.status_code} "
        f"WWW-Authenticate: {resp.headers.get('WWW-Authenticate')}")
    show(tok("lectura escritura presentacion"), "POST /token del agente pidiendo scope presentacion")
    show(http.get("/api/v1/customers", headers={"Authorization": "Bearer token-falso"}), "GET con token inválido")

    # ------------------------------------------------------------ 2
    section("2. Adaptador: datos sucios del legacy -> modelos limpios")
    raw = [dict(r) for r in legacy_erp.db().execute("SELECT * FROM DUESCHED ORDER BY DS_ID")]
    clean, dropped = A.adapt_many(raw, A.adapt_obligation)
    for r in raw[:4]:
        log(f"crudo  : {json.dumps(r, ensure_ascii=False)}")
        c = next(o for o in clean if o.id == r["DS_ID"])
        log(f"limpio : {c.model_dump_json()}")
    cust = dict(legacy_erp.db().execute("SELECT * FROM CUSTMST WHERE CM_ID = 1").fetchone())
    log(f"crudo  : {json.dumps(cust, ensure_ascii=False)}")
    log(f"limpio : {A.adapt_client(cust).model_dump_json()}")
    log(f"filas: {len(raw)} crudas, {len(clean)} limpias, {len(dropped)} descartada(s): "
        f"{[(d['DS_TAX'], d['DS_DUEDATE']) for d in dropped]}")

    # ------------------------------------------------------------ 3
    section("3. Servidor MCP de la PE4 sobre el legacy (mismo contrato)")
    from agent import _mcp_call, _mcp_list_tools
    tools = asyncio.run(_mcp_list_tools())
    for t in tools:
        log(f"- {t.name}({', '.join(t.input_schema.get('properties', {}))})")
    ok, text = asyncio.run(_mcp_call("get_client_status", {"client_cuit": LAPACHOS, "period": "2026-10"}))
    log(f"call_tool get_client_status -> ok={ok}")
    log(json.dumps(json.loads(text), ensure_ascii=False, indent=2))

    # ------------------------------------------------------------ 4 y 5
    section("4. Webhook seguro con cola (formato WhatsApp Business)")
    from fastapi.testclient import TestClient

    from webhook_app import create_app
    from whatsapp_channel import agent_runner, handle_event, sample_payload, signed_headers
    secret = os.environ["WEBHOOK_SECRET"]
    run = agent_runner(args.model)
    timings: dict[str, float] = {}

    def processor(event):
        start = time.perf_counter()
        result = handle_event(event, run)
        timings[event["event_id"]] = time.perf_counter() - start
        return result

    app = create_app(processor, RUN_DIR / "events.sqlite", secret=secret)
    with TestClient(app) as hook:
        def post(payload, ts=None, key=secret):
            body = json.dumps(payload, ensure_ascii=False).encode()
            start = time.perf_counter()
            resp = hook.post("/webhook", content=body, headers=signed_headers(key, body, ts))
            return resp, (time.perf_counter() - start) * 1000

        msg1 = sample_payload("5493810000003", "Hola, ¿qué le vence a Ferretería Los Lapachos en octubre?",
                              "wamid.HBgNNTQ5MzgxMDAwMDAwMxUCABIYFDNBQjQ1")
        resp, _ = post(msg1, key="secreto-equivocado")
        show(resp, "firma HMAC inválida")
        old = int(time.time()) - 6 * 60
        resp, _ = post(sample_payload("5493810000003", "mensaje viejo", "wamid.OLD", ts=old), ts=old)
        show(resp, "evento de hace 6 minutos")
        log(f"\nentrante (WhatsApp Business): {json.dumps(msg1['entry'][0]['changes'][0]['value']['messages'][0], ensure_ascii=False)}")
        resp, ms = post(msg1)
        log(f"evento válido -> HTTP {resp.status_code} en {ms:.0f} ms: {resp.json()}")
        resp, ms = post(msg1)
        log(f"mismo event_id otra vez -> HTTP {resp.status_code} en {ms:.0f} ms: {resp.json()}")
        msg2 = sample_payload("5493810000003", "Registrá en el sistema la proyección de octubre de Ferretería "
                                               "Los Lapachos.", "wamid.HBgNNTQ5MzgxMDAwMDAwMxUCABIYFDNBQjQ2")
        resp, ms = post(msg2)
        log(f"segundo mensaje (pide una escritura) -> HTTP {resp.status_code} en {ms:.0f} ms: {resp.json()}")
        log("\n... el trabajador procesa la cola en segundo plano (agente real) ...")
        hook.app.state.queue.join()
        section("5. Canal: estado de los eventos y respuestas enviadas al servidor de prueba")
        for e in hook.get("/events").json():
            secs = timings.get(e["event_id"], 0)
            log(f"evento {e['event_id'][-12:]} de {e['sender']}: status={e['status']} intentos={e['attempts']} "
                f"(agente {secs:.1f} s)")
        for m in mock_whatsapp.SENT:
            log(f"POST /v21.0/{m['phone_number_id']}/messages -> to={m['to']} id={m['id']}")
            log(f"  \"{m['text']['body']}\"")
        writes = legacy_erp.db().execute("SELECT COUNT(*) FROM AUDITLOG").fetchone()[0]
        log(f"escrituras en el ERP mientras la proyección espera la aprobación de un socio: {writes}")

    # ------------------------------------------------------------ 6
    section("6. Sistema caído: reintentos con tope")
    legacy_erp.set_outage(True)
    client = LegacyClient(base_url=legacy.url)
    start = time.perf_counter()
    try:
        client.get("/api/v1/customers")
    except LegacyUnavailable as err:
        for a in client.attempts:
            log(f"  {a}")
        log(f"LegacyUnavailable tras {(time.perf_counter() - start):.1f} s: {err}")
    legacy_erp.set_outage(False)
    log("(la respuesta del agente ante la caída está en la conversación C7 de run_conversations.py)")
    log("```")

    out = ROOT / "results" / f"pe5_integration_demo_{stamp}.md"
    out.write_text("\n".join(LINES) + "\n", encoding="utf-8")
    print(f"\nGuardado en {out.relative_to(ROOT)}")
    wa.stop()
    legacy.stop()


if __name__ == "__main__":
    main()
