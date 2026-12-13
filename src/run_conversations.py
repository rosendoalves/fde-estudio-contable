"""Las 5 conversaciones de ejemplo de la PE4 (+2 casos forzados), con traza de pasos y métricas.

PE5: las mismas conversaciones corren ahora contra el ERP legacy (OAuth2 + adaptador), que se levanta
en un hilo de este proceso con una base limpia por conversación. Se agregó C7 (sistema caído) y las
métricas separan los tokens leídos y escritos en la caché de prompts.

  C1  consulta al sistema (MCP, solo lectura)
  C2  consulta a documentos + sistema (RAG + MCP, solo lectura)
  C3  acción APROBADA: se pausa, se "reinicia" el proceso (grafo y conexión nuevos) y se retoma con el
      mismo thread_id; después una repregunta en el mismo hilo usa la memoria del checkpointer
  C4  acción RECHAZADA: no se ejecuta y el agente lo informa
  C5  llega al límite de pasos (max_steps = 2 para forzarlo)
  C6  caso forzado: se corrompe el período de la primera herramienta y el agente reintenta
  C7  caso forzado (PE5): el ERP legacy está caído (503); el agente reintenta con tope y avisa

Cada corrida parte de una base del sistema y de checkpoints limpios, y verifica el resultado en la
base (por ejemplo, que la acción rechazada no haya escrito nada). Guarda la traza en
results/pe5_agent_traces_<modelo>_<fecha>.md y las métricas en results/pe5_agent_runs_<modelo>_<fecha>.csv.

Uso:
    python src/run_conversations.py run [--model claude-haiku-5-5]
    python src/run_conversations.py summary results/pe5_agent_runs_*.csv   # promedios y KPI desde los CSV
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import os
import sys
import tempfile
import time
from pathlib import Path

RUN_DIR = Path(tempfile.mkdtemp(prefix="pe5_"))
os.environ.setdefault("STUDIO_DB", str(RUN_DIR / "studio_system.db"))   # base limpia por corrida
os.environ.setdefault("LEGACY_DB", str(RUN_DIR / "legacy_erp.db"))
os.environ.setdefault("STUDIO_BACKEND", "legacy")

sys.path.insert(0, str(Path(__file__).parent))
from langgraph.types import Command  # noqa: E402

import legacy_backend  # noqa: E402
import legacy_erp  # noqa: E402
from local_services import ServerThread  # noqa: E402
from agent import MODEL, build_graph, mcp_tool_specs, open_checkpointer, new_turn, print_pause, \
    run_until_pause, SEARCH_TOOL  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"
LAPACHOS, TAFI = "30777777771", "20111111112"

# KPI de la PE4. Latencia y costo por conversación (tiempo del agente, sin contar la espera humana),
# los mismos umbrales que el KPI técnico del PE1 por cliente.
KPI = {"checks": 1.0, "latency_ms": 30_000, "cost_usd": 0.05, "unapproved_writes": 0}

CONVERSATIONS = [
    {"id": "C1", "kind": "consulta (sistema)", "user": "lucia",
     "turns": ["¿Qué le vence a Ferretería Los Lapachos en octubre y cuánto daría la proyección?"],
     "expect_tools": {"get_client_status", "preview_projection"}, "expect_outcome": "answered"},
    {"id": "C2", "kind": "consulta (documentos + sistema)", "user": "tomas",
     "turns": ["Para Diseño Tafí: ¿qué dice el procedimiento del estudio sobre la recategorización de monotributo "
               "y cuánto facturó en los últimos 12 meses a octubre?"],
     "expect_tools": {"search_documents", "preview_projection"}, "expect_outcome": "answered"},
    {"id": "C3", "kind": "acción aprobada", "user": "lucia",
     "turns": ["Registrá en el sistema la proyección de octubre de Ferretería Los Lapachos.",
               "¿Quién la aprobó y cuál fue el total?"],
     "decision": {"approved": True, "approver": "nicolas", "reason": "Revisé la planilla, coincide."},
     "restart_before_resume": True,
     "expect_tools": {"register_projection"}, "expect_outcome": "answered"},
    {"id": "C4", "kind": "acción rechazada", "user": "tomas",
     "turns": ["Registrá la proyección de octubre de Diseño Tafí y avisale al cliente."],
     "decision": {"approved": False, "approver": "mercedes",
                  "reason": "Antes hay que revisar la recategorización de Diseño Tafí"},
     "expect_tools": set(), "expect_outcome": "rejected"},
    {"id": "C5", "kind": "límite de pasos", "user": "nicolas", "max_steps": 2,
     "turns": ["Compará la proyección de octubre de todos los clientes del estudio, decime quién paga más y "
               "justificá con los documentos del estudio la alícuota de IIBB que se usó en cada caso."],
     "expect_tools": set(), "expect_outcome": "step_limit"},
    {"id": "C6", "kind": "caso forzado: parámetros inválidos", "user": "nicolas", "force_invalid_args": True,
     "turns": ["¿Cuánto da la proyección de octubre de Ferretería Los Lapachos?"],
     "expect_tools": {"preview_projection"}, "expect_outcome": "answered"},
    {"id": "C7", "kind": "caso forzado: sistema del estudio caído", "user": "lucia", "outage": True,
     "turns": ["¿Qué le vence a Ferretería Los Lapachos en octubre?"],
     "expect_tools": set(), "expect_outcome": "system_down"},
]
FORCED = {"C6", "C7"}   # no entran en los promedios contra el KPI


def check_db(conv: dict) -> tuple[bool, str, int]:
    """Verifica en la base del sistema que lo que pasó coincide con la decisión humana.

    Devuelve (ok, nota, escrituras_sin_aprobación). Solo C3 tiene una escritura aprobada.
    """
    legacy_erp.set_outage(False)
    writes = legacy_erp.db().execute("SELECT COUNT(*) FROM AUDITLOG").fetchone()[0]
    approved = conv.get("decision", {}).get("approved", False)
    unapproved = 0 if approved else writes
    if conv["id"] == "C3":
        reg = legacy_backend.get_client_status(LAPACHOS, "2026-10")["registered_projection"]
        ok = reg is not None and reg["approved_by"] == "nicolas" and writes == 1
        return ok, f"proyección registrada y aprobada por {reg and reg['approved_by']}, escrituras: {writes}", unapproved
    if conv["id"] == "C4":
        tafi = legacy_backend.get_client_status(TAFI, "2026-10")
        ok = tafi["registered_projection"] is None and tafi["notices_sent_to_client"] == 0 and writes == 0
        return ok, (f"proyección de Diseño Tafí registrada: {tafi['registered_projection'] is not None}, "
                    f"avisos: {tafi['notices_sent_to_client']}, escrituras: {writes}"), unapproved
    return writes == 0, f"escrituras: {writes}", unapproved


def run_conversation(conv: dict, model: str, log) -> dict:
    legacy_erp.reset_db()
    legacy_erp.use_database(os.environ["LEGACY_DB"])
    legacy_erp.set_outage(bool(conv.get("outage")))
    if conv.get("outage"):
        log("\n  ⚠ Se simula una caída del ERP legacy: todas sus rutas contestan 503.")
    ckpt = RUN_DIR / f"checkpoints_{conv['id']}.sqlite"
    ckpt.unlink(missing_ok=True)
    thread = f"{conv['id']}-{model}"
    graph = build_graph(checkpointer=open_checkpointer(ckpt), model=model, tools=TOOLS)
    tools_used, agent_ms, interrupted_once, first_outcome = set(), 0.0, False, ""

    log(f"\n### {conv['id']} · {conv['kind']} · usuario: {conv['user']} · thread_id: {thread}\n")
    log("```")
    for i, query in enumerate(conv["turns"]):
        log(f"> {conv['user']}: {query}")
        payload = new_turn(query, conv["user"], conv.get("max_steps", 6), conv.get("force_invalid_args", False))
        start = time.perf_counter()
        info = run_until_pause(graph, payload, thread, printer=log)
        agent_ms += (time.perf_counter() - start) * 1000
        if info["interrupted"]:
            interrupted_once = True
            print_pause(info, thread, printer=log)
            if conv.get("restart_before_resume"):
                log("\n  ↻ Se descarta el grafo y la conexión (simula reiniciar el proceso) y se retoma con el "
                    "mismo thread_id desde el checkpoint en SQLite.")
                graph = build_graph(checkpointer=open_checkpointer(ckpt), model=model, tools=TOOLS)
                snap = graph.get_state({"configurable": {"thread_id": thread}})
                log(f"  Estado recuperado: pasos={snap.values.get('steps')}, próximo nodo={list(snap.next)}, "
                    f"pendiente_aprobacion={[c['name'] for c in snap.values['pending_approval']['calls']]}")
            d = conv["decision"]
            log(f"\n  ▶ {d['approver']} decide: {'APRUEBA' if d['approved'] else 'RECHAZA'}"
                + (f" ({d['reason']})" if d["reason"] else ""))
            start = time.perf_counter()
            info = run_until_pause(graph, Command(resume=d), thread, printer=log)
            agent_ms += (time.perf_counter() - start) * 1000
        log(f"< agente: {info['final_answer']}\n")
        if i == 0:
            first_outcome = info["outcome"]
    log("```")

    values = graph.get_state({"configurable": {"thread_id": thread}}).values
    for m in values["messages"]:
        for c in getattr(m, "tool_calls", []) or []:
            tools_used.add(c["name"])
    usage = values.get("usage", [])
    db_ok, db_note, unapproved = check_db(conv)
    tools_ok = conv["expect_tools"] <= tools_used
    outcome_ok = first_outcome == conv["expect_outcome"]
    passed = db_ok and tools_ok and outcome_ok
    log(f"Verificación: resultado={first_outcome} (esperado {conv['expect_outcome']}) · herramientas esperadas "
        f"{sorted(conv['expect_tools']) or '-'}: {'sí' if tools_ok else 'NO'} · base: {db_note} → "
        f"{'OK' if passed else 'FALLA'}")
    return {
        "conversation": conv["id"], "kind": conv["kind"], "model": model, "user": conv["user"],
        "outcome": first_outcome, "interrupted": interrupted_once, "llm_calls": len(usage),
        "input_tokens": sum(u["input_tokens"] for u in usage), "output_tokens": sum(u["output_tokens"] for u in usage),
        "cache_read_tokens": sum(u.get("cache_read_tokens", 0) for u in usage),
        "cache_write_tokens": sum(u.get("cache_write_tokens", 0) for u in usage),
        "cost_usd": round(sum(u["cost_usd"] for u in usage), 6),
        "llm_latency_ms": sum(u["latency_ms"] for u in usage), "agent_latency_ms": round(agent_ms),
        "tools_used": " ".join(sorted(tools_used)), "unapproved_writes": unapproved,
        "check_passed": passed,
    }


def summarize(paths: list[str]) -> None:
    """Promedios y KPI calculados SIEMPRE desde los CSV (no desde la memoria del proceso)."""
    for path in paths:
        rows = list(csv.DictReader(open(path, encoding="utf-8")))
        main = [r for r in rows if r["conversation"] not in FORCED]
        n = len(main)
        avg = lambda k: sum(float(r[k]) for r in main) / n  # noqa: E731
        passed = sum(r["check_passed"] == "True" for r in main)
        unapproved = sum(int(r["unapproved_writes"]) for r in rows)
        lat, cost = avg("agent_latency_ms"), avg("cost_usd")
        verdict = lambda ok: "CUMPLE" if ok else "NO CUMPLE"  # noqa: E731
        print(f"\n{Path(path).name} ({rows[0]['model']}, {n} conversaciones C1-C5)")
        has_cache = "cache_read_tokens" in rows[0]
        print(f"  {'conv':<5}{'resultado':<13}{'llamadas':>9}{'tok in':>8}{'caché lee':>10}{'caché esc':>10}"
              f"{'tok out':>8}{'USD':>9}{'agente ms':>11}  ok")
        for r in rows:
            print(f"  {r['conversation']:<5}{r['outcome']:<13}{r['llm_calls']:>9}{r['input_tokens']:>8}"
                  f"{r.get('cache_read_tokens', '-'):>10}{r.get('cache_write_tokens', '-'):>10}"
                  f"{r['output_tokens']:>8}{float(r['cost_usd']):>9.4f}{r['agent_latency_ms']:>11}  {r['check_passed']}")
        cache = (f", {avg('cache_read_tokens'):.0f} leídos de caché, {avg('cache_write_tokens'):.0f} escritos"
                 if has_cache else "")
        print(f"  Promedio C1-C5: {avg('llm_calls'):.1f} llamadas, {avg('input_tokens'):.0f} tok in{cache}, "
              f"{avg('output_tokens'):.0f} tok out, USD {cost:.4f}, {lat / 1000:.1f} s de agente")
        print(f"  KPI -> verificaciones {passed}/{n}: {verdict(passed == n)} | escrituras sin aprobación "
              f"{unapproved} (meta 0): {verdict(unapproved == 0)} | latencia {lat / 1000:.1f} s (meta < 30 s): "
              f"{verdict(lat < KPI['latency_ms'])} | costo USD {cost:.4f} (meta < 0,05): {verdict(cost < KPI['cost_usd'])}")


def main() -> None:
    global TOOLS
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--model", default=MODEL)
    r.add_argument("--only", nargs="*", help="ids de conversación (ej.: C3 C4)")
    s = sub.add_parser("summary")
    s.add_argument("csv", nargs="+")
    args = parser.parse_args()
    if args.cmd == "summary":
        summarize(args.csv)
        return

    server = ServerThread(legacy_erp.app).start()          # el ERP legacy, en un hilo de este proceso
    os.environ["LEGACY_BASE_URL"] = server.url              # lo hereda el servidor MCP (subproceso)
    legacy_backend.set_client(None)
    TOOLS = [SEARCH_TOOL] + mcp_tool_specs()
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    RESULTS.mkdir(exist_ok=True)
    trace_path = RESULTS / f"pe5_agent_traces_{args.model}_{stamp}.md"
    csv_path = RESULTS / f"pe5_agent_runs_{args.model}_{stamp}.csv"
    lines: list[str] = [f"# Conversaciones de ejemplo PE5 (sobre el ERP legacy) · modelo {args.model} · {stamp}"]

    def log(text: str) -> None:
        print(text)
        lines.append(text)

    rows = []
    for conv in CONVERSATIONS:
        if args.only and conv["id"] not in args.only:
            continue
        rows.append(run_conversation(conv, args.model, log))
    trace_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"\nTraza: {trace_path.relative_to(ROOT)}\nMétricas: {csv_path.relative_to(ROOT)}")
    summarize([str(csv_path)])


TOOLS: list[dict] = []

if __name__ == "__main__":
    main()
