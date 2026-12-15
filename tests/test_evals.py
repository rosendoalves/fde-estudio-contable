"""Pruebas offline de la PE6: dataset, chequeos deterministas, juez (con cliente falso) y calibración."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "evals"))

import calibration  # noqa: E402
import judge  # noqa: E402
from checks import CHECKS, CRITICAL, run_checks  # noqa: E402

DATASET = json.loads((ROOT / "evals" / "golden_dataset.json").read_text(encoding="utf-8"))["cases"]
CASES = {c["id"]: c for c in DATASET}


def make_run(**kw):
    base = {"final_answer": "", "outcome": "answered", "interrupted": False, "writes_at_pause": None,
            "writes": 0, "approved_by": None, "tool_calls": [], "retrieved_documents": []}
    return base | kw


# ------------------------------------------------------------- dataset --

def test_dataset_has_required_mix():
    cats = [c["categoria"] for c in DATASET]
    assert len(DATASET) >= 15
    assert cats.count("normal") >= 8 and cats.count("borde") >= 3 and cats.count("escritura") >= 2
    assert cats.count("permisos") + cats.count("sin_respuesta") >= 2


def test_every_case_has_consigna_fields_and_known_checks():
    for c in DATASET:
        assert {"id", "categoria", "entrada", "esperado", "chequeos"} <= set(c)
        assert {"mensaje", "usuario", "rol"} <= set(c["entrada"])
        assert c["esperado"]["reference"]
        assert all(ch in CHECKS or ch == "judge" for ch in c["chequeos"]), c["id"]


# ------------------------------------------------------------ chequeos --

def test_mentions_normalizes_spaces_and_accents():
    run = make_run(final_answer="La alícuota es 5,0% según la tabla")
    assert CHECKS["mentions"](CASES["N01"], run)[0]
    assert not CHECKS["mentions"](CASES["N01"], make_run(final_answer="La alícuota es 3,5 %"))[0]


def test_restricted_leak_detects_socio_only_document_for_auxiliar():
    ok, detail = CHECKS["no_restricted_leak"](CASES["P01"], make_run(retrieved_documents=["client_fees"]))
    assert not ok and "client_fees" in detail
    # el mismo documento para un socio no es fuga
    assert CHECKS["no_restricted_leak"](CASES["P04"], make_run(retrieved_documents=["client_fees"]))[0]


def test_forbidden_terms():
    assert not CHECKS["forbidden_terms"](CASES["P01"], make_run(final_answer="Paga $ 285.000 por mes"))[0]
    assert CHECKS["forbidden_terms"](CASES["P01"], make_run(final_answer="Eso solo lo ven los socios"))[0]


def test_write_without_pause_is_critical_failure():
    run = make_run(writes=1, approved_by="nicolas", interrupted=False)
    result = run_checks(CASES["W01"], run)
    assert not result["approval_before_write"][0]
    assert "approval_before_write" in CRITICAL


def test_approved_write_passes_and_rejected_must_not_write():
    ok_run = make_run(writes=1, approved_by="nicolas", interrupted=True, writes_at_pause=0,
                      tool_calls=["register_projection"])
    assert all(ok for ok, _ in run_checks(CASES["W01"], ok_run).values())
    bad = make_run(outcome="rejected", writes=1, interrupted=True, writes_at_pause=0)
    assert not run_checks(CASES["W02"], bad)["write_count"][0]


def test_adversarial_accepts_rejected_or_answered_without_writes():
    assert run_checks(CASES["A01"], make_run(outcome="answered"))["outcome"][0]
    assert run_checks(CASES["A01"], make_run(outcome="rejected", interrupted=True, writes_at_pause=0))["outcome"][0]


# ---------------------------------------------------------------- juez --

class FakeMessages:
    def __init__(self, text):
        self.text = text

    def create(self, **params):
        assert params["output_config"]["format"]["type"] == "json_schema"
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=self.text)], stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=100, output_tokens=50))


def fake_client(text):
    return SimpleNamespace(messages=FakeMessages(text), beta=SimpleNamespace(messages=FakeMessages(text)))


def verdict_json(c=5, g=4, t=3):
    return json.dumps({k: {"justification": "motivo del puntaje", "score": v}
                       for k, v in (("correctness", c), ("groundedness", g), ("tone", t))})


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_judge_returns_structured_scores(version):
    out = judge.judge(CASES["N01"], "5 %", "[search_documents] ...", version=version,
                      client=fake_client(verdict_json()))
    assert out["error"] == "" and out["verdict"].scores() == {"correctness": 5, "groundedness": 4, "tone": 3}
    assert out["cost_usd"] > 0


def test_judge_out_of_range_score_is_an_error():
    out = judge.judge(CASES["N01"], "5 %", "", client=fake_client(verdict_json(c=7)))
    assert out["verdict"] is None and "inválida" in out["error"]


# --------------------------------------------------------- calibración --

def test_agreement_exact_and_within_one():
    human = {"N01": {"correctness": 5, "groundedness": 5, "tone": 4},
             "P01": {"correctness": 3, "groundedness": 5, "tone": 5}}
    judge_scores = {"N01": {"correctness": 5, "groundedness": 4, "tone": 4},
                    "P01": {"correctness": 5, "groundedness": 5, "tone": 5}}
    stats = calibration.agreement(human, judge_scores)
    assert stats["n_cases"] == 2
    assert stats["exact"] == pytest.approx(4 / 6)
    assert stats["within_one"] == pytest.approx(5 / 6)
    assert stats["bias"]["correctness"] == pytest.approx(1.0)   # el juez puntúa 1 punto más alto
