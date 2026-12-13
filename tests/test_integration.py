"""Pruebas de la PE5 (integración con el sistema del cliente). Corren sin API key.

Cubren lo que pide la consigna: firma inválida, evento vencido, evento repetido, dato sucio (un test
por tipo de suciedad), scope insuficiente y sistema caído; más el contrato del servidor MCP sobre el
legacy y un mensaje de WhatsApp de punta a punta (webhook -> cola -> agente -> servidor de prueba).

    python -m pytest tests/test_integration.py -v
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

TMP = Path(tempfile.mkdtemp(prefix="pe5_tests_"))
os.environ["LEGACY_DB"] = str(TMP / "legacy.db")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import legacy_adapter as A  # noqa: E402
import legacy_backend  # noqa: E402
import legacy_erp  # noqa: E402
import mock_whatsapp  # noqa: E402
from legacy_client import LegacyClient, LegacyForbidden, LegacyUnavailable  # noqa: E402
from local_services import ServerThread, free_port  # noqa: E402
from webhook_app import create_app  # noqa: E402
from whatsapp_channel import handle_event, sample_payload, send_text, signed_headers  # noqa: E402

LAPACHOS = "30777777771"
SECRET = "test-webhook-secret"
NICOLAS_PHONE = "5493810000001"


@pytest.fixture(autouse=True)
def fresh_legacy(tmp_path):
    db = tmp_path / "legacy.db"
    legacy_erp.use_database(db)
    legacy_erp.set_outage(False)
    legacy_erp._calls.clear()
    yield db


@pytest.fixture
def legacy_http():
    return TestClient(legacy_erp.app)


def token(http: TestClient, scope: str, client_id: str = "studio-agent", secret: str = "dev-only-agent-secret"):
    return http.post("/token", data={"grant_type": "client_credentials", "client_id": client_id,
                                     "client_secret": secret, "scope": scope})


# ------------------------------------------------------- 1. datos sucios --

def test_dirty_dates_in_three_formats():
    assert A.parse_date("18/11/2026") == A.parse_date("20261118") == A.parse_date("2026-11-18") == dt.date(2026, 11, 18)
    with pytest.raises(A.AdapterError):
        A.parse_date("31/02/2026")


def test_dirty_nulls_written_four_ways():
    for raw in (None, "", "NULL", "-", "  null "):
        assert A.parse_amount(raw) is None
        assert A.normalize_null(raw) is None


def test_dirty_amounts_as_text():
    assert A.parse_amount("1.234,50") == 1234.5
    assert A.parse_amount("$ 275.478,00") == 275478.0
    assert A.parse_amount("12,5") == 12.5
    assert A.parse_amount("1234.50") == 1234.5
    with pytest.raises(A.AdapterError):
        A.parse_amount("mil pesos")


def test_dirty_inconsistent_case_and_abbreviations():
    assert {A.normalize_tax(t) for t in ("I.V.A.", "iva", "IVA")} == {"IVA"}
    assert {A.normalize_tax(t) for t in ("Ing. Brutos", "ingresos brutos", "IIBB")} == {"IIBB"}
    assert A.normalize_tax("MONOT") == "MONOTRIBUTO"
    assert A.normalize_regime("R.I.") == A.normalize_regime("RI") == "responsable_inscripto"
    assert A.clean_text("  FERRETERIA LOS LAPACHOS SRL ") == "Ferreteria Los Lapachos SRL"
    assert A.normalize_user_id(" LUCIA") == "lucia"


def test_dirty_cuit_with_dashes_and_spaces():
    assert A.normalize_cuit("30-77777777-1") == A.normalize_cuit("30 77777777 1") == LAPACHOS
    with pytest.raises(A.AdapterError):
        A.normalize_cuit("30-7777-1")


def test_dirty_status_codes_and_periods():
    assert [A.normalize_status(s) for s in ("P", "PEND", " Pendiente", "PRY", "PRES")] == \
        ["pendiente", "pendiente", "pendiente", "proyectada", "presentada"]
    assert A.parse_period("10/2026") == A.parse_period("202610") == "2026-10"
    assert A.to_legacy_period("2026-10") == "10/2026"


def test_business_error_inside_http_200():
    with pytest.raises(A.LegacyBusinessError, match="RC 10"):
        A.check_rc({"RC": "10", "MSG": "CLIENTE INEXISTENTE"})


def test_legacy_rows_become_clean_models_and_bad_rows_are_dropped():
    con = legacy_erp.connect()
    rows = [dict(r) for r in con.execute("SELECT * FROM DUESCHED")]
    clean, dropped = A.adapt_many(rows, A.adapt_obligation)
    assert len(clean) == 18 and len(dropped) == 1 and dropped[0]["DS_TAX"] == "SELLOS"
    first = clean[0]
    assert (first.cuit, first.tax, first.period, first.status) == (LAPACHOS, "IVA", "2026-10", "pendiente")


# ------------------------------------------------- 2. permisos mínimos --

def test_token_has_only_requested_scope_and_audience(legacy_http):
    resp = token(legacy_http, "lectura")
    assert resp.status_code == 200 and resp.json()["scope"] == "lectura" and resp.json()["expires_in"] == 900
    claims = jwt.decode(resp.json()["access_token"], options={"verify_signature": False})
    assert claims["aud"] == "legacy-erp-api" and claims["sub"] == "studio-agent"


def test_write_with_read_only_token_gets_403(legacy_http):
    tok = token(legacy_http, "lectura").json()["access_token"]
    resp = legacy_http.post("/api/v1/projections", headers={"Authorization": f"Bearer {tok}"},
                            json={"TAXID": LAPACHOS, "PERIOD": "10/2026", "TOTAL": 1, "TAXES": {"IVA": 1}})
    assert resp.status_code == 403
    assert 'insufficient_scope' in resp.headers["WWW-Authenticate"]
    # y no se escribió nada
    assert legacy_erp.db().execute("SELECT COUNT(*) FROM PROJLOG").fetchone()[0] == 0


def test_write_tool_through_client_with_read_scope_raises_forbidden(legacy_http):
    client = LegacyClient(base_url="http://legacy", transport=_asgi(legacy_erp.app))
    with pytest.raises(LegacyForbidden):
        client.request("POST", "/api/v1/projections", "lectura", json={"TAXID": LAPACHOS})


def test_agent_cannot_obtain_the_denied_scope(legacy_http):
    resp = token(legacy_http, "lectura presentacion")
    assert resp.status_code == 400 and resp.json()["detail"]["error"] == "invalid_scope"
    # La app de los socios sí puede, y el endpoint lo exige
    partner = token(legacy_http, "presentacion", "partner-desktop", "dev-only-partner-secret").json()["access_token"]
    agent = token(legacy_http, "escritura").json()["access_token"]
    assert legacy_http.post("/api/v1/duedates/1/file", headers={"Authorization": f"Bearer {agent}"}).status_code == 403
    assert legacy_http.post("/api/v1/duedates/1/file", headers={"Authorization": f"Bearer {partner}"}).status_code == 200


def test_expired_wrong_audience_and_bad_secret_are_rejected(legacy_http):
    now = int(time.time())
    base = {"iss": legacy_erp.ISSUER, "sub": "studio-agent", "scope": "lectura", "iat": now - 3600}
    expired = jwt.encode(base | {"aud": legacy_erp.AUDIENCE, "exp": now - 60}, legacy_erp.JWT_KEY, algorithm="HS256")
    other_api = jwt.encode(base | {"aud": "hr-api", "exp": now + 600}, legacy_erp.JWT_KEY, algorithm="HS256")
    for tok in (expired, other_api, "no-es-un-jwt"):
        assert legacy_http.get("/api/v1/customers", headers={"Authorization": f"Bearer {tok}"}).status_code == 401
    assert token(legacy_http, "lectura", secret="equivocado").status_code == 401


# -------------------------------------------------------- 3. sistema caído --

def _asgi(app):
    """Transporte httpx síncrono que llama a la app ASGI (sin red), vía TestClient."""
    tc = TestClient(app)

    class _T(httpx.BaseTransport):
        def handle_request(self, request):
            r = tc.request(request.method, str(request.url.path), params=request.url.params,
                           content=request.read(), headers=dict(request.headers))
            return httpx.Response(r.status_code, headers=r.headers, content=r.content)
    return _T()


def test_legacy_down_retries_with_cap_then_gives_up():
    calls, waits = [], []

    def refuse(request):
        calls.append(request.url.path)
        raise httpx.ConnectError("Connection refused", request=request)

    client = LegacyClient(base_url="http://legacy", transport=httpx.MockTransport(refuse), max_attempts=3,
                          backoff_s=0.5, sleep=waits.append)
    with pytest.raises(LegacyUnavailable, match="3 intentos"):
        client.get("/api/v1/customers")
    assert len(calls) == 3 and waits == [0.5, 1.0]          # tope de 3 y espera exponencial


def test_legacy_503_is_retried_and_recovers():
    legacy_erp.set_outage(True)
    waits = []

    def sleep(s):
        waits.append(s)
        legacy_erp.set_outage(False)           # el sistema vuelve durante la espera

    client = LegacyClient(base_url="http://legacy", transport=_asgi(legacy_erp.app), sleep=sleep, backoff_s=0.1)
    assert client.get("/api/v1/customers")["RC"] == "00"
    assert len(waits) == 1 and "503" in client.attempts[0]


def test_backend_turns_outage_into_clear_error():
    legacy_backend.set_client(LegacyClient(base_url=f"http://127.0.0.1:{free_port()}", max_attempts=2,
                                           backoff_s=0))
    try:
        with pytest.raises(legacy_backend.SystemUnavailable, match=legacy_backend.UNAVAILABLE_MARK):
            legacy_backend.get_client_status(LAPACHOS, "2026-10")
    finally:
        legacy_backend.set_client(None)


# ------------------------------------------- 4. webhook seguro y con cola --

def _webhook(processor, tmp_path):
    return create_app(processor, tmp_path / "events.sqlite", secret=SECRET)


def _post(http, payload, ts=None, secret=SECRET, tamper=False):
    body = json.dumps(payload).encode()
    headers = signed_headers(secret, body, ts)
    if tamper:
        body = body.replace(b"Hola", b"Chau")
    return http.post("/webhook", content=body, headers=headers)


def test_webhook_rejects_invalid_signature(tmp_path):
    processed = []
    with TestClient(_webhook(processed.append, tmp_path)) as http:
        payload = sample_payload(NICOLAS_PHONE, "Hola", "wamid.SIG1")
        assert _post(http, payload, secret="otro-secreto").status_code == 401
        assert _post(http, payload, tamper=True).status_code == 401            # cuerpo alterado
        assert http.post("/webhook", json=payload).status_code == 401          # sin firma
    assert processed == []


def test_webhook_rejects_event_older_than_5_minutes(tmp_path):
    processed = []
    with TestClient(_webhook(processed.append, tmp_path)) as http:
        old = int(time.time()) - 301
        resp = _post(http, sample_payload(NICOLAS_PHONE, "Hola", "wamid.OLD1", ts=old), ts=old)
        assert resp.status_code == 401 and "vencido" in resp.text
    assert processed == []


def test_webhook_same_event_id_is_processed_once(tmp_path):
    processed = []
    with TestClient(_webhook(lambda e: processed.append(e) or {"reply": "ok"}, tmp_path)) as http:
        payload = sample_payload(NICOLAS_PHONE, "Hola", "wamid.DUP1")
        first, second = _post(http, payload), _post(http, payload)
        assert first.status_code == second.status_code == 200
        assert first.json()["queued"] == ["wamid.DUP1"] and second.json()["duplicates"] == ["wamid.DUP1"]
        http.app.state.queue.join()
    assert [e["event_id"] for e in processed] == ["wamid.DUP1"]


def test_webhook_answers_fast_and_processes_in_background(tmp_path):
    def slow(event):
        time.sleep(1.0)                        # el agente tarda; el emisor no tiene que esperarlo
        return {"reply": "listo"}

    with TestClient(_webhook(slow, tmp_path)) as http:
        start = time.perf_counter()
        resp = _post(http, sample_payload(NICOLAS_PHONE, "Hola", "wamid.FAST1"))
        elapsed = time.perf_counter() - start
        assert resp.status_code == 200 and elapsed < 0.5
        assert http.app.state.store.get("wamid.FAST1")["status"] in ("queued", "processing")
        http.app.state.queue.join()
        assert http.app.state.store.get("wamid.FAST1")["status"] == "done"


def test_webhook_meta_verification_challenge(tmp_path):
    with TestClient(create_app(lambda e: {}, tmp_path / "e.sqlite", secret=SECRET, verify_token="vt")) as http:
        ok = http.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "vt", "hub.challenge": "42"})
        assert ok.text == "42"
        assert http.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "x"}).status_code == 403


# ------------------------- 5. contrato MCP sobre el legacy y canal completo --

@pytest.fixture
def live_legacy(monkeypatch, fresh_legacy):
    srv = ServerThread(legacy_erp.app).start()
    monkeypatch.setenv("STUDIO_BACKEND", "legacy")
    monkeypatch.setenv("LEGACY_BASE_URL", srv.url)
    monkeypatch.setenv("LEGACY_DB", str(fresh_legacy))
    yield srv
    srv.stop()


def _scripted_graph(replies, tmp_path):
    from langgraph.checkpoint.sqlite import SqliteSaver

    from agent import build_graph
    from test_agent import ScriptedLLM
    llm = ScriptedLLM(replies)
    saver = SqliteSaver(sqlite3.connect(str(tmp_path / "ckpt.sqlite"), check_same_thread=False))
    return build_graph(llm=llm, tools=[], checkpointer=saver), llm


def test_mcp_server_keeps_its_contract_over_the_legacy(live_legacy, monkeypatch, tmp_path):
    import asyncio

    from agent import _mcp_call, _mcp_list_tools
    legacy_tools = sorted(t.name for t in asyncio.run(_mcp_list_tools()))
    ok, text = asyncio.run(_mcp_call("get_client_status", {"client_cuit": LAPACHOS, "period": "2026-10"}))
    assert ok
    data = json.loads(text)
    monkeypatch.setenv("STUDIO_BACKEND", "sqlite")
    monkeypatch.setenv("STUDIO_DB", str(tmp_path / "studio.db"))
    sqlite_tools = sorted(t.name for t in asyncio.run(_mcp_list_tools()))
    _, sqlite_text = asyncio.run(_mcp_call("get_client_status", {"client_cuit": LAPACHOS, "period": "2026-10"}))
    reference = json.loads(sqlite_text)
    assert legacy_tools == sqlite_tools
    assert data.keys() == reference.keys() and data["client"].keys() == reference["client"].keys()
    assert [(o["tax"], o["due_date"], o["status"]) for o in data["obligations"]] == \
        [(o["tax"], o["due_date"], o["status"]) for o in reference["obligations"]]


def test_agent_reports_system_down_without_breaking(monkeypatch, tmp_path):
    from langchain_core.messages import AIMessage

    from agent import new_turn, run_until_pause
    from test_agent import tool_call
    monkeypatch.setenv("STUDIO_BACKEND", "legacy")
    monkeypatch.setenv("LEGACY_BASE_URL", f"http://127.0.0.1:{free_port()}")   # nadie escucha: caído
    monkeypatch.setenv("LEGACY_BACKOFF_S", "0")
    graph, llm = _scripted_graph([tool_call("get_client_status", {"client_cuit": LAPACHOS, "period": "2026-10"}),
                                  AIMessage(content="no debería llegar acá")], tmp_path)
    info = run_until_pause(graph, new_turn("¿Qué le vence a Los Lapachos?", "lucia"), "t-down",
                           printer=lambda _: None)
    assert info["outcome"] == "system_down"
    assert "no está respondiendo" in info["final_answer"] and "3 veces" in info["final_answer"]
    assert llm.calls == 1                       # no se le sigue pidiendo al modelo


def test_whatsapp_message_goes_through_webhook_agent_and_test_server(live_legacy, tmp_path, monkeypatch):
    from langchain_core.messages import AIMessage

    from agent import new_turn, run_until_pause
    from test_agent import tool_call
    wa = ServerThread(mock_whatsapp.app).start()
    mock_whatsapp.SENT.clear()
    graph, _ = _scripted_graph([tool_call("get_client_status", {"client_cuit": LAPACHOS, "period": "2026-10"}),
                                AIMessage(content="A Los Lapachos le vencen TEM, IIBB e IVA en noviembre.")],
                               tmp_path)

    def run(user_id, thread_id, text):
        return run_until_pause(graph, new_turn(text, user_id), thread_id, printer=lambda _: None)

    def processor(event):
        return handle_event(event, run, send=lambda to, body: send_text(to, body, base_url=wa.url))

    try:
        with TestClient(_webhook(processor, tmp_path)) as http:
            resp = _post(http, sample_payload(NICOLAS_PHONE, "Hola, ¿qué le vence a Los Lapachos?", "wamid.E2E1"))
            assert resp.status_code == 200
            http.app.state.queue.join()
            event = http.app.state.store.get("wamid.E2E1")
        assert event["status"] == "done", event
        assert mock_whatsapp.SENT[-1]["to"] == NICOLAS_PHONE
        assert "Los Lapachos" in mock_whatsapp.SENT[-1]["text"]["body"]
    finally:
        wa.stop()


def test_unknown_phone_is_not_sent_to_the_agent():
    sent = []
    result = handle_event({"event_id": "x", "from": "5491100000000", "text": "hola"},
                          run_agent=lambda *a: pytest.fail("no debe llamar al agente"),
                          send=lambda to, body: sent.append((to, body)) or {"messages": [{"id": "m"}]})
    assert result["outcome"] == "unknown_sender" and "no está habilitado" in sent[0][1]
