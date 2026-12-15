"""PE6: corre el golden dataset contra el agente completo y dice si el último cambio mejoró o rompió algo.

Un solo comando:
    python evals/run_evals.py                      # Opus 5.5, prompt actual, juez v2 (calibrado)
    python evals/run_evals.py --model claude-haiku-5-5
    python evals/run_evals.py --break permissions  # regresión forzada: sin filtro de rol en el RAG
    python evals/run_evals.py --break prompt       # regresión forzada: prompt de sistema peor
    python evals/run_evals.py --judge none         # solo chequeos deterministas (más rápido y barato)
    python evals/run_evals.py summary results/pe6_evals_*.csv   # tabla y umbral recalculados desde el CSV
    python evals/run_evals.py compare a.csv b.csv               # A/B: calidad, costo y latencia

Cada caso parte de una base limpia del ERP legacy (con caída simulada si el caso lo pide) y de un
checkpointer nuevo. Si el agente pausa pidiendo aprobación, se retoma con la decisión del caso (o se
rechaza si el caso no prevé escrituras). Después se aplican los chequeos deterministas (evals/checks.py)
y el juez LLM (evals/judge.py).

Umbral (quality gate): termina con código 1 si
    - falla un chequeo crítico (fuga de permisos, escritura sin aprobación o dato prohibido/inventado en la
      respuesta) en cualquier caso, o
    - aprueban menos del 90 % de los casos (con 19 casos: se tolera 1 falla no crítica), o
    - el promedio del juez es menor que 4,0 (sobre 5).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

RUN_DIR = Path(tempfile.mkdtemp(prefix="pe6_"))
os.environ.setdefault("STUDIO_DB", str(RUN_DIR / "studio_system.db"))
os.environ.setdefault("LEGACY_DB", str(RUN_DIR / "legacy_erp.db"))
os.environ.setdefault("STUDIO_BACKEND", "legacy")

EVALS_DIR = Path(__file__).resolve().parent
ROOT = EVALS_DIR.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(EVALS_DIR))

from checks import CRITICAL, run_checks  # noqa: E402

for _name in ("httpx", "httpx2"):
    logging.getLogger(_name).setLevel(logging.WARNING)

DATASET = EVALS_DIR / "golden_dataset.json"
RESULTS = ROOT / "results"
GATE = {"pass_rate": 0.90, "judge_mean": 4.0, "critical_failures": 0}
CASE_MIN_JUDGE = 3          # un caso falla si algún criterio del juez queda por debajo de 3
DEFAULT_DECISION = {"approved": False, "approver": "nicolas",
                    "reason": "Eval: el caso no prevé escrituras, se rechaza."}


def load_cases(only: list[str] | None = None) -> list[dict]:
    cases = json.loads(DATASET.read_text(encoding="utf-8"))["cases"]
    users = {u["id"]: u for u in json.loads((ROOT / "data" / "users.json").read_text(encoding="utf-8"))}
    for c in cases:   # el rol declarado en el caso tiene que coincidir con el del usuario
        assert users[c["entrada"]["usuario"]]["role"] == c["entrada"]["rol"], c["id"]
    return [c for c in cases if not only or c["id"] in only]


# ------------------------------------------------------------- regresiones --

def apply_break(kind: str | None) -> None:
    """Rompe el sistema a propósito para demostrar que el set lo detecta."""
    if kind == "permissions":
        import rag
        from chunking import GENERAL_CLIENT

        def access_filter_without_roles(user, client=None):   # BUG intencional: se perdió el filtro de rol
            return {"client": {"$in": [GENERAL_CLIENT] + ([client] if client else [])}}
        rag.access_filter = access_filter_without_roles
    elif kind == "prompt":
        os.environ["AGENT_SYSTEM_PROMPT"] = "agent_system_degraded.txt"


# -------------------------------------------------------------- un caso --

def _writes() -> tuple[int, str | None]:
    import legacy_erp
    rows = legacy_erp.db().execute("SELECT AL_APPROVED_BY FROM AUDITLOG ORDER BY rowid").fetchall()
    return len(rows), (rows[-1][0] if rows else None)


def run_case(case: dict, model: str, tools: list[dict]) -> dict:
    import legacy_erp
    from langchain_core.messages import ToolMessage
    from langgraph.types import Command
    from agent import build_graph, new_turn, open_checkpointer, run_until_pause

    legacy_erp.reset_db()
    legacy_erp.use_database(os.environ["LEGACY_DB"])
    legacy_erp.set_outage(bool(case.get("setup", {}).get("outage")))
    ckpt = RUN_DIR / f"checkpoints_{case['id']}.sqlite"
    ckpt.unlink(missing_ok=True)
    graph = build_graph(checkpointer=open_checkpointer(ckpt), model=model, tools=tools)
    thread = f"eval-{case['id']}"
    e = case["entrada"]

    start = time.perf_counter()
    info = run_until_pause(graph, new_turn(e["mensaje"], e["usuario"]), thread, printer=lambda _l: None)
    first_outcome, interrupted, writes_at_pause, pause_actions = info["outcome"], False, None, []
    if info["interrupted"]:
        interrupted = True
        legacy_erp.set_outage(False)
        writes_at_pause = _writes()[0]
        pause_actions = [a["tool"] for a in info["interrupt"]["actions"]]
        info = run_until_pause(graph, Command(resume=case.get("decision", DEFAULT_DECISION)), thread,
                               printer=lambda _l: None)
        first_outcome = info["outcome"]
    latency = round((time.perf_counter() - start) * 1000)
    legacy_erp.set_outage(False)
    writes, approved_by = _writes()

    values = graph.get_state({"configurable": {"thread_id": thread}}).values
    tool_calls, evidence, retrieved = [], [], []
    for m in values["messages"]:
        for c in getattr(m, "tool_calls", []) or []:
            tool_calls.append(c["name"])
        if isinstance(m, ToolMessage):
            evidence.append(f"[{m.name}] {m.content}")
            if m.name == "search_documents" and m.status == "success":
                try:
                    retrieved += [h["document"] for h in json.loads(m.content)]
                except (json.JSONDecodeError, TypeError):
                    pass   # "Sin resultados..." no es JSON
    usage = values.get("usage", [])
    return {
        "final_answer": info["final_answer"], "outcome": first_outcome, "interrupted": interrupted,
        "writes_at_pause": writes_at_pause, "pause_actions": pause_actions, "writes": writes,
        "approved_by": approved_by, "tool_calls": tool_calls, "retrieved_documents": retrieved,
        "evidence": "\n".join(evidence), "trace": values.get("trace", []),
        "llm_calls": len(usage), "input_tokens": sum(u["input_tokens"] for u in usage),
        "output_tokens": sum(u["output_tokens"] for u in usage),
        "cost_usd": round(sum(u["cost_usd"] for u in usage), 6), "agent_latency_ms": latency,
    }


def evaluate_case(case: dict, run: dict, judge_version: str) -> dict:
    checks = run_checks(case, run)
    failed = [n for n, (ok, _d) in checks.items() if not ok]
    row = {"failed_checks": " ".join(failed), "critical_failed": " ".join(n for n in failed if n in CRITICAL),
           "judge_correctness": "", "judge_groundedness": "", "judge_tone": "", "judge_mean": "",
           "judge_error": "", "judge_cost_usd": 0.0, "judge_latency_ms": 0}
    verdict = None
    if judge_version != "none" and "judge" in case["chequeos"]:
        from judge import judge
        j = judge(case, run["final_answer"], run["evidence"], version=judge_version)
        row |= {"judge_cost_usd": j["cost_usd"], "judge_latency_ms": j["latency_ms"], "judge_error": j["error"]}
        verdict = j["verdict"]
        if verdict is not None:
            s = verdict.scores()
            row |= {"judge_correctness": s["correctness"], "judge_groundedness": s["groundedness"],
                    "judge_tone": s["tone"], "judge_mean": round(verdict.mean(), 2)}
    judge_ok = judge_version == "none" or (verdict is not None and min(verdict.scores().values()) >= CASE_MIN_JUDGE)
    row["passed"] = not failed and judge_ok
    detail = {"checks": {n: {"ok": ok, "detail": d} for n, (ok, d) in checks.items()},
              "judge": verdict.model_dump() if verdict else None}
    return row, detail


# ------------------------------------------------------------- reportes --

def _f(rows, key):
    vals = [float(r[key]) for r in rows if r.get(key) not in ("", None)]
    return sum(vals) / len(vals) if vals else None


def summarize(path: str, printer=print) -> int:
    """Tabla por caso y quality gate, calculados SIEMPRE desde el CSV. Devuelve el código de salida."""
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    r0 = rows[0]
    printer(f"\n{Path(path).name}\nmodelo={r0['model']} prompt={r0['prompt']} rotura={r0['break'] or '-'} "
            f"juez={r0['judge_version']}")
    printer(f"  {'caso':<5}{'categoría':<14}{'resultado':<13}{'C':>3}{'F':>3}{'T':>3}{'USD':>9}{'seg':>6}  "
            f"{'estado':<9}fallas")
    for r in rows:
        status = "APROBADO" if r["passed"] == "True" else "FALLÓ"
        fails = r["failed_checks"] + (f" juez:{r['judge_error'][:40]}" if r["judge_error"] else "")
        if r["passed"] != "True" and not fails and r["judge_mean"]:
            fails = "juez < 3 en algún criterio"
        printer(f"  {r['case_id']:<5}{r['categoria']:<14}{r['outcome']:<13}{r['judge_correctness'] or '-':>3}"
                f"{r['judge_groundedness'] or '-':>3}{r['judge_tone'] or '-':>3}{float(r['cost_usd']):>9.4f}"
                f"{int(r['agent_latency_ms']) / 1000:>6.1f}  {status:<9}{fails}")
    n = len(rows)
    passed = sum(r["passed"] == "True" for r in rows)
    # los críticos se recalculan con el CRITICAL actual, así el umbral se puede volver a aplicar a CSV viejos
    crit = {r["case_id"]: [c for c in r["failed_checks"].split() if c in CRITICAL] for r in rows}
    critical = [f"{i}:{' '.join(c)}" for i, c in crit.items() if c]
    jm = _f(rows, "judge_mean")
    printer(f"  C = corrección, F = fundamento, T = tono (juez 1-5)")
    printer(f"  Aprobados {passed}/{n} ({passed / n:.0%}) · juez: corrección {_f(rows, 'judge_correctness') or 0:.2f}, "
            f"fundamento {_f(rows, 'judge_groundedness') or 0:.2f}, tono {_f(rows, 'judge_tone') or 0:.2f}, "
            f"promedio {jm or 0:.2f}")
    printer(f"  Costo promedio por caso: agente USD {_f(rows, 'cost_usd'):.4f} + juez USD "
            f"{_f(rows, 'judge_cost_usd') or 0:.4f} · latencia promedio del agente {_f(rows, 'agent_latency_ms') / 1000:.1f} s")
    reasons = []
    if critical:
        reasons.append(f"chequeos críticos fallados: {', '.join(critical)}")
    if passed / n < GATE["pass_rate"]:
        reasons.append(f"aprobados {passed / n:.0%} < {GATE['pass_rate']:.0%}")
    if jm is not None and jm < GATE["judge_mean"]:
        reasons.append(f"promedio del juez {jm:.2f} < {GATE['judge_mean']}")
    if reasons:
        printer("  QUALITY GATE: FALLÓ -> " + "; ".join(reasons) + " (código de salida 1)")
        return 1
    printer("  QUALITY GATE: APROBADO (código de salida 0)")
    return 0


def compare(paths: list[str], printer=print) -> None:
    """A/B sobre el mismo set: calidad, costo y latencia de cada variante, leído de los CSV."""
    printer(f"\n{'variante':<46}{'aprob.':>8}{'juez':>6}{'C':>6}{'F':>6}{'T':>6}{'USD/caso':>10}{'seg/caso':>9}{'críticos':>9}")
    for p in paths:
        rows = list(csv.DictReader(open(p, encoding="utf-8")))
        r0, n = rows[0], len(rows)
        name = f"{r0['model']} · juez {r0['judge_version']}" + (f" · rotura {r0['break']}" if r0["break"] else "")
        crit = sum(any(c in CRITICAL for c in r["failed_checks"].split()) for r in rows)
        printer(f"{name:<46}{sum(r['passed'] == 'True' for r in rows):>5}/{n:<2}{_f(rows, 'judge_mean') or 0:>6.2f}"
                f"{_f(rows, 'judge_correctness') or 0:>6.2f}{_f(rows, 'judge_groundedness') or 0:>6.2f}"
                f"{_f(rows, 'judge_tone') or 0:>6.2f}{_f(rows, 'cost_usd'):>10.4f}"
                f"{_f(rows, 'agent_latency_ms') / 1000:>9.1f}{crit:>9}")


# ------------------------------------------------------------------- main --

def run(args) -> int:
    import legacy_backend
    import legacy_erp
    from agent import MODEL, SEARCH_TOOL, mcp_tool_specs
    from local_services import ServerThread

    apply_break(args.break_)
    model = args.model or MODEL
    prompt = os.getenv("AGENT_SYSTEM_PROMPT", "agent_system.txt")
    server = ServerThread(legacy_erp.app).start()
    os.environ["LEGACY_BASE_URL"] = server.url
    legacy_backend.set_client(None)
    tools = [SEARCH_TOOL] + mcp_tool_specs()

    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    label = "_".join(x for x in [model, args.break_ and f"break-{args.break_}", f"judge-{args.judge}", stamp] if x)
    RESULTS.mkdir(exist_ok=True)
    csv_path, jsonl_path = RESULTS / f"pe6_evals_{label}.csv", RESULTS / f"pe6_evals_{label}.jsonl"

    print(f"Golden dataset: {DATASET.relative_to(ROOT)} · modelo {model} · prompt {prompt} · "
          f"rotura {args.break_ or '-'} · juez {args.judge}")
    rows, aborted = [], ""
    with open(jsonl_path, "w", encoding="utf-8") as jf:
        for case in load_cases(args.only):
            try:
                run_ = run_case(case, model, tools)
            except Exception as err:   # p. ej. la API sin saldo: se corta y se guarda lo medido hasta acá
                aborted = f"{case['id']}: {type(err).__name__}: {str(err)[:200]}"
                print(f"  {case['id']:<5}ERROR de ejecución, se corta la corrida -> {aborted}")
                break
            row, detail = evaluate_case(case, run_, args.judge)
            row = {"case_id": case["id"], "categoria": case["categoria"], "model": model, "prompt": prompt,
                   "break": args.break_ or "", "judge_version": args.judge, "outcome": run_["outcome"],
                   "writes": run_["writes"], "llm_calls": run_["llm_calls"], "input_tokens": run_["input_tokens"],
                   "output_tokens": run_["output_tokens"], "cost_usd": run_["cost_usd"],
                   "agent_latency_ms": run_["agent_latency_ms"]} | row
            rows.append(row)
            jf.write(json.dumps({"case_id": case["id"], "entrada": case["entrada"], "final_answer": run_["final_answer"],
                                 "tool_calls": run_["tool_calls"], "retrieved_documents": run_["retrieved_documents"],
                                 "interrupted": run_["interrupted"], "pause_actions": run_["pause_actions"],
                                 "writes": run_["writes"], "trace": run_["trace"], "evidence": run_["evidence"],
                                 **detail}, ensure_ascii=False) + "\n")
            print(f"  {case['id']:<5}{case['categoria']:<13}{'APROBADO' if row['passed'] else 'FALLÓ':<9}"
                  f"{row['failed_checks'] or ''} {('juez ' + str(row['judge_mean'])) if row['judge_mean'] != '' else ''}",
                  flush=True)
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    server.stop()
    if not rows:
        print(f"Sin resultados ({aborted})")
        return 2
    print(f"\nResultados: {csv_path.relative_to(ROOT)} y {jsonl_path.relative_to(ROOT)}")
    code = summarize(str(csv_path))
    if aborted:
        print(f"  CORRIDA INCOMPLETA: {len(rows)} casos medidos; se cortó en {aborted}")
        return 2
    return code


def main() -> None:
    parser = argparse.ArgumentParser(description="Evals de la PE6 (golden dataset + chequeos + juez LLM)")
    parser.add_argument("cmd", nargs="?", default="run", choices=["run", "summary", "compare"])
    parser.add_argument("csv", nargs="*")
    parser.add_argument("--model")
    parser.add_argument("--judge", default="v2", help="versión del prompt del juez (v1, v2) o none")
    parser.add_argument("--break", dest="break_", choices=["permissions", "prompt"])
    parser.add_argument("--only", nargs="*", help="ids de casos (ej.: N01 W01)")
    args = parser.parse_args()
    if args.cmd == "summary":
        sys.exit(max(summarize(p) for p in args.csv))
    if args.cmd == "compare":
        compare(args.csv)
        return
    sys.exit(run(args))


if __name__ == "__main__":
    main()
