"""Pruebas offline del agente PE4 (sin API key): un modelo falso con respuestas guionadas.

Usan el servidor MCP real (subproceso stdio) sobre una base SQLite temporal, así que prueban de
punta a punta el grafo, la pausa con interrupt, el checkpointer y las herramientas.
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

TMP = tempfile.mkdtemp()
os.environ["STUDIO_DB"] = str(Path(TMP) / "studio.db")      # antes de importar: lo lee el servidor MCP
os.environ["STUDIO_BACKEND"] = "sqlite"   # estas pruebas son las de la PE4 (sistema simulado en SQLite)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from langchain_core.messages import AIMessage  # noqa: E402
from langgraph.checkpoint.sqlite import SqliteSaver  # noqa: E402
from langgraph.types import Command  # noqa: E402

import studio_system  # noqa: E402
from agent import SEARCH_TOOL, build_graph, mcp_tool_specs, new_turn, run_until_pause  # noqa: E402

LAPACHOS = "30777777771"


class ScriptedLLM:
    """Devuelve las respuestas en orden, como si fuera el modelo."""

    def __init__(self, replies: list[AIMessage]):
        self.replies = list(replies)
        self.calls = 0

    def bind_tools(self, _tools):
        return self

    def invoke(self, _messages):
        self.calls += 1
        return self.replies.pop(0)


def tool_call(name: str, args: dict, i: int = 1) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{name}_{i}"}])


class AgentTest(unittest.TestCase):
    def setUp(self):
        studio_system.reset()
        self.db = Path(TMP) / f"checkpoints_{self._testMethodName}.sqlite"

    def graph(self, llm):
        saver = SqliteSaver(sqlite3.connect(str(self.db), check_same_thread=False))
        return build_graph(llm=llm, tools=[], checkpointer=saver)

    def test_read_only_query(self):
        llm = ScriptedLLM([tool_call("get_client_status", {"client_cuit": LAPACHOS, "period": "2026-10"}),
                           AIMessage(content="Le vencen IVA, IIBB y TEM.")])
        info = run_until_pause(self.graph(llm), new_turn("¿Qué le vence?", "lucia"), "t-read", printer=lambda _: None)
        self.assertFalse(info["interrupted"])
        self.assertEqual(info["outcome"], "answered")
        self.assertEqual(info["steps"], 2)

    def test_write_pauses_and_resumes_after_restart(self):
        llm = ScriptedLLM([tool_call("register_projection", {"client_cuit": LAPACHOS, "period": "2026-10"}),
                           AIMessage(content="Listo, registrada.")])
        info = run_until_pause(self.graph(llm), new_turn("Registrala", "lucia"), "t-ok", printer=lambda _: None)
        self.assertTrue(info["interrupted"])
        self.assertEqual(info["interrupt"]["actions"][0]["params"]["requested_by"], "lucia")
        # Nada se escribió todavía
        self.assertIsNone(studio_system.get_client_status(LAPACHOS, "2026-10")["registered_projection"])
        # "Reinicio": grafo y conexión nuevos, mismo thread_id
        info = run_until_pause(self.graph(llm), Command(resume={"approved": True, "approver": "nicolas"}),
                               "t-ok", printer=lambda _: None)
        self.assertFalse(info["interrupted"])
        status = studio_system.get_client_status(LAPACHOS, "2026-10")
        self.assertEqual(status["registered_projection"]["approved_by"], "nicolas")

    def test_rejected_action_is_not_executed(self):
        llm = ScriptedLLM([tool_call("register_projection", {"client_cuit": LAPACHOS, "period": "2026-10"})])
        g = self.graph(llm)
        run_until_pause(g, new_turn("Registrala", "lucia"), "t-no", printer=lambda _: None)
        info = run_until_pause(g, Command(resume={"approved": False, "approver": "mercedes", "reason": "Faltan NC"}),
                               "t-no", printer=lambda _: None)
        self.assertEqual(info["outcome"], "rejected")
        self.assertIn("Faltan NC", info["final_answer"])
        self.assertIsNone(studio_system.get_client_status(LAPACHOS, "2026-10")["registered_projection"])
        self.assertEqual(llm.calls, 1)    # tras el rechazo no vuelve a llamar al modelo

    def test_auxiliar_cannot_approve(self):
        llm = ScriptedLLM([tool_call("register_projection", {"client_cuit": LAPACHOS, "period": "2026-10"})])
        g = self.graph(llm)
        run_until_pause(g, new_turn("Registrala", "lucia"), "t-aux", printer=lambda _: None)
        info = run_until_pause(g, Command(resume={"approved": True, "approver": "tomas"}), "t-aux",
                               printer=lambda _: None)
        self.assertEqual(info["outcome"], "rejected")
        self.assertIsNone(studio_system.get_client_status(LAPACHOS, "2026-10")["registered_projection"])

    def test_step_limit(self):
        llm = ScriptedLLM([tool_call("list_clients", {}, i) for i in range(5)])
        info = run_until_pause(self.graph(llm), new_turn("Compará todo", "nicolas", max_steps=2), "t-limit",
                               printer=lambda _: None)
        self.assertEqual(info["outcome"], "step_limit")
        self.assertEqual(llm.calls, 2)
        self.assertIn("máximo de 2 pasos", info["final_answer"])

    def test_invalid_args_reach_the_model_as_error(self):
        llm = ScriptedLLM([tool_call("preview_projection", {"client_cuit": LAPACHOS, "period": "2026-10"}, 1),
                           tool_call("preview_projection", {"client_cuit": LAPACHOS, "period": "2026-10"}, 2),
                           AIMessage(content="Total 453.678")])
        g = self.graph(llm)
        run_until_pause(g, new_turn("Proyectá", "nicolas", force_invalid_args=True), "t-bad", printer=lambda _: None)
        msgs = g.get_state({"configurable": {"thread_id": "t-bad"}}).values["messages"]
        tool_msgs = [m for m in msgs if m.type == "tool"]
        self.assertEqual(tool_msgs[0].status, "error")
        self.assertIn("period", tool_msgs[0].content)
        self.assertEqual(tool_msgs[1].status, "success")

    def test_model_never_sees_approval_fields(self):
        specs = {t["name"]: t for t in mcp_tool_specs()}
        self.assertEqual(len(specs), 6)
        for name in ("register_projection", "send_projection_to_client"):
            self.assertNotIn("approved_by", specs[name]["input_schema"]["properties"])
        self.assertIn("query", SEARCH_TOOL["input_schema"]["properties"])


if __name__ == "__main__":
    unittest.main()
