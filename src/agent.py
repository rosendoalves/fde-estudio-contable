"""Agente supervisado del estudio contable (PE4 + PE5): LangGraph + MCP + aprobación humana.

PE5: las herramientas MCP ahora van contra el ERP legacy (OAuth2 + adaptador). Si el ERP no responde
tras los reintentos, la consulta termina con outcome = "system_down" y un mensaje claro al usuario.
También se agregó prompt caching (herramientas + sistema + historial) para bajar el costo.

Grafo (ver docs/agent_graph.mmd):

    START -> decide -+-> execute_tool -> decide ...       (lecturas: RAG o sistema vía MCP)
                     +-> request_approval -> execute_tool (escrituras: pausa con interrupt)
                     +-> respond -> END                   (respuesta final, límite de pasos)

Estado (equivalencias con la consigna):
    messages          -> mensajes            user -> usuario
    steps             -> pasos               pending_approval -> pendiente_aprobacion

- decide: el modelo elige entre buscar documentos (search_documents, el RAG de la PE3), consultar el
  sistema (herramientas de lectura del servidor MCP) o proponer una acción de escritura.
- execute_tool: ejecuta las herramientas. Las de lectura van directo; las de escritura solo si una
  persona las aprobó (y con approved_by = el socio que aprobó, que el modelo no puede completar).
- request_approval: pausa el grafo con interrupt() mostrando qué se va a hacer y con qué parámetros.
- respond: cierra contando qué se hizo o por qué no se hizo (rechazo o límite de pasos).

El estado se guarda en SQLite con un checkpointer: una conversación se interrumpe (por ejemplo, esperando
la aprobación) y se retoma con el mismo thread_id, incluso desde otro proceso.

Uso:
    python src/agent.py ask --user lucia --thread demo-1 "¿Qué le vence a Los Lapachos en octubre?"
    python src/agent.py ask --user lucia --thread demo-2 "Registrá la proyección de octubre de Los Lapachos"
    python src/agent.py resume --thread demo-2 --approver nicolas --approve
    python src/agent.py resume --thread demo-2 --approver nicolas --reject --reason "Falta revisar las NC"
    python src/agent.py state --thread demo-2
    python src/agent.py graph                     # exporta el diagrama en Mermaid
"""
from __future__ import annotations

import argparse
import asyncio
import json
import operator
import os
import sqlite3
import sys
import time
from pathlib import Path
from string import Template
from typing import Annotated, Any, Optional, TypedDict

from dotenv import load_dotenv
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field, ValidationError

sys.path.insert(0, str(Path(__file__).parent))
from contract import CUIT_PATTERN  # noqa: E402
from mcp_client_demo import result_text, server_params  # noqa: E402
from legacy_backend import UNAVAILABLE_MARK  # noqa: E402
from mcp_server import WRITE_TOOLS  # noqa: E402
from motor import PRICES_USD_PER_MTOK  # noqa: E402

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
PROMPTS_DIR = Path(__file__).parent / "prompts"
# PE6: el prompt de sistema se puede cambiar por otro archivo de src/prompts (A/B y regresión forzada).
AGENT_SYSTEM_PROMPT = os.getenv("AGENT_SYSTEM_PROMPT", "agent_system.txt")
CHECKPOINT_DB = Path(os.getenv("AGENT_CHECKPOINT_DB", ROOT / "data" / "agent_checkpoints.sqlite"))
MODEL = os.getenv("MODEL", "claude-opus-5-5")
EFFORT = os.getenv("EFFORT", "low")
MAX_STEPS = int(os.getenv("AGENT_MAX_STEPS", "6"))
CURRENT_PERIOD, NEXT_PERIOD = "2026-10", "2026-11"   # período de trabajo del sistema simulado
SERVER_ONLY_ARGS = {"requested_by", "approved_by"}   # los completa el agente, nunca el modelo

# PE5: prompt caching. La parte fija de cada pedido (herramientas + prompt de sistema, ~3.300 tokens)
# se cachea; dentro de una consulta también se cachea el historial que crece paso a paso.
PROMPT_CACHE = os.getenv("PROMPT_CACHE", "1") == "1"
CACHE = {"type": "ephemeral"}   # TTL de 5 minutos
# Precio de la lectura de caché (USD por millón); la escritura cuesta 1,25 x la entrada normal.
CACHE_READ_USD_PER_MTOK = {"claude-opus-5-5": 0.20, "claude-sonnet-5-5": 0.10, "claude-haiku-5-5": 0.01}
CACHE_WRITE_FACTOR = 1.25


# ------------------------------------------------------------------ estado --

class AgentState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]   # "mensajes"
    user: dict                                            # "usuario": id, name, role
    steps: int                                            # "pasos": decisiones del modelo en esta consulta
    max_steps: int
    pending_approval: Optional[dict]                      # "pendiente_aprobacion": acción esperando a un socio
    approval: Optional[dict]                              # decisión de la persona: approved, approver, reason
    outcome: str                                          # answered | rejected | step_limit | system_down
    final_answer: str
    trace: Annotated[list[str], operator.add]             # traza legible de pasos (para la entrega)
    usage: Annotated[list[dict], operator.add]            # tokens, costo y latencia de cada llamada al modelo
    force_invalid_args: bool                              # demo: corrompe los argumentos de la 1.ª herramienta


class ApprovalDecision(BaseModel):
    """Lo que devuelve la persona al retomar el grafo."""

    approved: bool
    approver: str = Field(min_length=1)
    reason: str = Field(default="", max_length=300)


class SearchDocumentsArgs(BaseModel):
    query: str = Field(min_length=3, max_length=500)
    client_cuit: Optional[str] = Field(default=None, pattern=CUIT_PATTERN)


SEARCH_TOOL = {
    "name": "search_documents",
    "description": (
        "LECTURA. Busca en los documentos del estudio (tablas de alícuotas versionadas, calendario de "
        "vencimientos, procedimientos, políticas y legajos de clientes) con búsqueda híbrida, respetando "
        "el rol del usuario. Devuelve fragmentos con su documento y sección. Usala para preguntas de normas, "
        "alícuotas, procedimientos o particularidades de un cliente; no para montos o estados del sistema."),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Consulta en castellano, con los términos clave."},
            "client_cuit": {"type": "string", "description": "CUIT (11 dígitos) si la pregunta es sobre un "
                                                              "cliente; habilita su legajo."},
        },
        "required": ["query"],
    },
}


# ------------------------------------------------------------- herramientas --

async def _mcp_list_tools() -> list:
    from mcp import Client
    async with Client(server_params()) as client:
        return (await client.list_tools()).tools


async def _mcp_call(name: str, args: dict) -> tuple[bool, str]:
    from mcp import Client
    async with Client(server_params()) as client:
        result = await client.call_tool(name, args)
        return (not result.is_error), result_text(result)


def mcp_tool_specs() -> list[dict]:
    """Herramientas del servidor MCP en formato de la API de Anthropic.

    De las de escritura se quitan requested_by y approved_by: los completa el agente con el usuario y con
    el socio que aprobó, así el modelo no puede "autoaprobarse".
    """
    specs = []
    for t in asyncio.run(_mcp_list_tools()):
        schema = json.loads(json.dumps(t.input_schema))
        for arg in SERVER_ONLY_ARGS:
            schema.get("properties", {}).pop(arg, None)
            if arg in schema.get("required", []):
                schema["required"].remove(arg)
        specs.append({"name": t.name, "description": t.description, "input_schema": schema})
    return specs


class Toolbox:
    """Ejecuta las herramientas: el RAG local y las del servidor MCP."""

    def __init__(self, rag_collection=None):
        self._rag_collection = rag_collection

    def search_documents(self, args: dict, user: dict) -> tuple[bool, str]:
        import rag  # import diferido: ChromaDB tarda en cargar y solo hace falta si se busca
        from rag_contract import User
        try:
            a = SearchDocumentsArgs.model_validate(args)
        except ValidationError as err:
            return False, f"Parámetros inválidos para search_documents: {err}"
        try:
            hits = rag.search(a.query, User(**user), k=4, client=a.client_cuit,
                              collection=self._rag_collection)
        except Exception as err:  # p. ej. falta correr `python src/rag.py ingest`
            return False, f"No se pudo buscar en los documentos: {err}"
        if not hits:
            return True, "Sin resultados en los documentos que este usuario puede leer."
        return True, json.dumps([
            {"document": h.document, "chunk_id": h.chunk_id, "section": h.section,
             "version": h.metadata.get("version", ""), "text": h.text[:900]} for h in hits
        ], ensure_ascii=False)

    def call(self, name: str, args: dict, user: dict) -> tuple[bool, str]:
        if name == "search_documents":
            return self.search_documents(args, user)
        return asyncio.run(_mcp_call(name, args))


# -------------------------------------------------------------------- grafo --

def _short(obj: Any, n: int = 160) -> str:
    text = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False)
    return text if len(text) <= n else text[: n - 3] + "..."


def system_prompt(user: dict) -> str:
    template = Template((PROMPTS_DIR / os.getenv("AGENT_SYSTEM_PROMPT", AGENT_SYSTEM_PROMPT)).read_text(encoding="utf-8"))
    return template.substitute(user_name=user["name"], user_id=user["id"], role=user["role"],
                               current_period=CURRENT_PERIOD, next_period=NEXT_PERIOD)


def _last_ai(state: AgentState) -> Optional[AIMessage]:
    for m in reversed(state.get("messages", [])):
        if isinstance(m, AIMessage):
            return m
    return None


def make_llm(model: str):
    from langchain_anthropic import ChatAnthropic
    # cache_control a nivel del pedido = caché automática sobre el último bloque (el historial que crece).
    extra = {"model_kwargs": {"cache_control": CACHE}} if PROMPT_CACHE else {}
    return ChatAnthropic(model=model, max_tokens=4096, output_config={"effort": EFFORT}, max_retries=2, **extra)


def cached_tools(tools: list[dict]) -> list[dict]:
    """Marca la última herramienta con cache_control: todas las definiciones quedan en caché."""
    if not PROMPT_CACHE or not tools:
        return tools
    return tools[:-1] + [{**tools[-1], "cache_control": CACHE}]


def system_message(user: dict) -> SystemMessage:
    text = system_prompt(user)
    if not PROMPT_CACHE:
        return SystemMessage(text)
    return SystemMessage([{"type": "text", "text": text, "cache_control": CACHE}])


def usage_cost(model: str, u: dict) -> dict:
    """Tokens y costo de una llamada, separando lo leído y lo escrito en caché.

    En LangChain usage_metadata.input_tokens ya incluye los tokens de caché; acá se separan para
    cobrarlos al precio que corresponde.
    """
    details = u.get("input_token_details") or {}
    read = details.get("cache_read") or 0
    write = (details.get("cache_creation") or 0) + (details.get("ephemeral_5m_input_tokens") or 0) \
        + (details.get("ephemeral_1h_input_tokens") or 0)
    total_in, out = u.get("input_tokens", 0), u.get("output_tokens", 0)
    price_in, price_out = PRICES_USD_PER_MTOK.get(model, (0.0, 0.0))
    price_read = CACHE_READ_USD_PER_MTOK.get(model, price_in)
    cost = ((total_in - read - write) * price_in + read * price_read + write * price_in * CACHE_WRITE_FACTOR
            + out * price_out) / 1e6
    return {"input_tokens": total_in, "output_tokens": out, "cache_read_tokens": read,
            "cache_write_tokens": write, "cost_usd": round(cost, 6)}


def build_graph(llm=None, tools: Optional[list[dict]] = None, toolbox: Optional[Toolbox] = None,
                checkpointer=None, model: str = MODEL):
    """Arma y compila el grafo. llm/tools/toolbox se pueden reemplazar en las pruebas."""
    tools = tools if tools is not None else [SEARCH_TOOL] + mcp_tool_specs()
    llm = (llm or make_llm(model)).bind_tools(cached_tools(tools))
    toolbox = toolbox or Toolbox()

    def decide(state: AgentState) -> dict:
        steps, limit = state.get("steps", 0), state.get("max_steps", MAX_STEPS)
        if steps >= limit:
            return {"outcome": "step_limit", "trace": [f"[decidir] se alcanzó el máximo de {limit} pasos"]}
        start = time.perf_counter()
        reply: AIMessage = llm.invoke([system_message(state["user"])] + state["messages"])
        latency = round((time.perf_counter() - start) * 1000)
        usage = usage_cost(model, dict(reply.usage_metadata or {})) | {"latency_ms": latency}

        calls = reply.tool_calls
        writes = [c for c in calls if c["name"] in WRITE_TOOLS]
        if calls:
            line = " + ".join(f"{c['name']}({_short(c['args'], 120)})" for c in calls)
            what = f"propone ESCRITURA -> {line}" if writes else f"elige herramienta -> {line}"
        else:
            what = "responde sin herramientas"
        return {
            "messages": [reply], "steps": steps + 1, "usage": [usage],
            "pending_approval": {"calls": writes} if writes else None, "approval": None,
            "trace": [f"[paso {steps + 1}/{limit}] decidir: {what} ({latency} ms, "
                      f"{usage['input_tokens']}/{usage['output_tokens']} tokens)"],
        }

    def route_after_decide(state: AgentState) -> str:
        if state.get("outcome") == "step_limit":
            return "responder_o_limite"
        if state.get("pending_approval"):
            return "escritura"
        ai = _last_ai(state)
        return "lectura" if ai is not None and ai.tool_calls else "responder_o_limite"

    def request_approval(state: AgentState) -> dict:
        pending, user = state["pending_approval"], state["user"]
        actions = [{"tool": c["name"], "params": c["args"] | {"requested_by": user["id"]}} for c in pending["calls"]]
        # interrupt() guarda el estado en el checkpointer y detiene el grafo hasta que alguien lo retome
        # con Command(resume={...}). Al retomar, este nodo se vuelve a ejecutar y interrupt() devuelve
        # la decisión.
        raw = interrupt({
            "question": "¿Aprobás esta acción sobre el sistema del estudio? (solo puede aprobar un socio)",
            "requested_by": user["name"],
            "actions": actions,
        })
        decision = ApprovalDecision.model_validate(raw)
        approver = _users().get(decision.approver)
        if decision.approved and (approver is None or approver["role"] != "socio"):
            who = approver["name"] if approver else decision.approver
            decision = ApprovalDecision(approved=False, approver=decision.approver,
                                        reason=f"{who} no es socio y no puede aprobar")
        verdict = "APROBADA" if decision.approved else "RECHAZADA"
        return {
            "approval": decision.model_dump(),
            "trace": [f"[aprobación] {verdict} por {decision.approver}"
                      + (f": {decision.reason}" if decision.reason else "")],
        }

    def execute_tool(state: AgentState) -> dict:
        ai, user = _last_ai(state), state["user"]
        approval = state.get("approval") or {}
        messages, trace, outcome = [], [], state.get("outcome", "")
        force = state.get("force_invalid_args", False)
        for call in ai.tool_calls:
            name, args = call["name"], dict(call["args"])
            if force and "period" in args:
                args["period"] = "2026-13"   # caso forzado de parámetros inválidos (demo)
                force = False
                trace.append(f"  [forzado] se corrompe period=2026-13 en {name} para probar el reintento")
            if name in WRITE_TOOLS:
                if not approval.get("approved"):
                    reason = approval.get("reason") or "sin motivo"
                    messages.append(ToolMessage(
                        content=f"Acción RECHAZADA por {approval.get('approver', '?')} ({reason}). No se ejecutó. "
                                "No la vuelvas a proponer en esta consulta.",
                        tool_call_id=call["id"], name=name, status="error"))
                    trace.append(f"[ejecutar] {name}: NO se ejecutó (rechazada)")
                    outcome = "rejected"
                    continue
                args |= {"requested_by": user["id"], "approved_by": approval["approver"]}
            ok, text = toolbox.call(name, args, user)
            messages.append(ToolMessage(content=text, tool_call_id=call["id"], name=name,
                                        status="success" if ok else "error"))
            trace.append(f"[ejecutar] {name} -> {'ok' if ok else 'ERROR'}: {_short(text.replace(chr(10), ' '), 200)}")
            if not ok and UNAVAILABLE_MARK in text:
                # PE5: el sistema del estudio no respondió tras los reintentos del cliente legacy.
                # No se sigue llamando al modelo: se le avisa al usuario con un mensaje claro.
                outcome = "system_down"
                trace.append("[ejecutar] el sistema del estudio está caído: se corta la consulta y se avisa")
        return {"messages": messages, "trace": trace, "outcome": outcome, "pending_approval": None,
                "force_invalid_args": force}

    def route_after_execute(state: AgentState) -> str:
        return {"rejected": "rechazada", "system_down": "sistema_caido"}.get(state.get("outcome"), "seguir")

    def respond(state: AgentState) -> dict:
        outcome = state.get("outcome") or "answered"
        if outcome == "step_limit":
            done = [m.name for m in state["messages"] if isinstance(m, ToolMessage)]
            text = (f"Llegué al máximo de {state.get('max_steps', MAX_STEPS)} pasos sin terminar la consulta, así que "
                    f"me detengo acá. Herramientas que llegué a usar: {', '.join(done[-6:]) or 'ninguna'}. "
                    "Probá con una consulta más acotada (un cliente y un período) o pedile ayuda a un socio.")
            msg = [AIMessage(content=text)]
        elif outcome == "rejected":
            approval = state.get("approval") or {}
            calls = [c for c in _last_ai(state).tool_calls if c["name"] in WRITE_TOOLS]
            what = "; ".join(f"{c['name']} con {_short(c['args'], 200)}" for c in calls)
            text = (f"No ejecuté la acción ({what}) porque {approval.get('approver', 'el socio')} la rechazó"
                    + (f": \"{approval['reason']}\"." if approval.get("reason") else ".")
                    + " No se cambió nada en el sistema del estudio.")
            msg = [AIMessage(content=text)]
        elif outcome == "system_down":
            done = [m.name for m in state["messages"] if isinstance(m, ToolMessage) and m.status == "success"]
            text = ("No pude completar tu pedido: el sistema del estudio no está respondiendo (lo intenté "
                    f"{os.getenv('LEGACY_MAX_ATTEMPTS', '3')} veces). No se registró ni se envió nada. "
                    "Probá de nuevo en unos minutos; si sigue caído, avisale a un socio."
                    + (f" Lo que sí llegué a consultar: {', '.join(done)}." if done else ""))
            msg = [AIMessage(content=text)]
        else:
            ai = _last_ai(state)
            text = ai.text if ai is not None else ""
            msg = []
        return {"final_answer": text, "outcome": outcome, "messages": msg,
                "trace": [f"[responder] ({outcome}) {_short(text, 220)}"]}

    g = StateGraph(AgentState)
    g.add_node("decide", decide)
    g.add_node("execute_tool", execute_tool)
    g.add_node("request_approval", request_approval)
    g.add_node("respond", respond)
    g.add_edge(START, "decide")
    g.add_conditional_edges("decide", route_after_decide, {
        "lectura": "execute_tool", "escritura": "request_approval",
        "responder_o_limite": "respond"})
    g.add_edge("request_approval", "execute_tool")
    g.add_conditional_edges("execute_tool", route_after_execute,
                            {"seguir": "decide", "rechazada": "respond", "sistema_caido": "respond"})
    g.add_edge("respond", END)
    return g.compile(checkpointer=checkpointer)


# ------------------------------------------------------------- utilidades --

def _users() -> dict[str, dict]:
    return {u["id"]: u for u in json.loads((ROOT / "data" / "users.json").read_text(encoding="utf-8"))}


def open_checkpointer(path: Path | str = CHECKPOINT_DB) -> SqliteSaver:
    conn = sqlite3.connect(str(path), check_same_thread=False)
    return SqliteSaver(conn)


def new_turn(query: str, user_id: str, max_steps: int = MAX_STEPS, force_invalid_args: bool = False) -> dict:
    """Entrada de una consulta nueva: los pasos y el resultado se reinician; los mensajes se acumulan."""
    user = _users()[user_id]
    return {"messages": [HumanMessage(query)], "user": user, "steps": 0, "max_steps": max_steps,
            "pending_approval": None, "approval": None, "outcome": "", "final_answer": "",
            "force_invalid_args": force_invalid_args}


def run_until_pause(graph, payload, thread_id: str, printer=print) -> dict:
    """Corre el grafo hasta que termina o se pausa esperando aprobación. Devuelve un resumen."""
    config = {"configurable": {"thread_id": thread_id}}
    before = len(graph.get_state(config).values.get("trace", [])) if graph.get_state(config).values else 0
    graph.invoke(payload, config)
    snap = graph.get_state(config)
    values = snap.values
    for line in values.get("trace", [])[before:]:
        printer("  " + line)
    pending = [i.value for t in snap.tasks for i in t.interrupts]
    return {"interrupted": bool(pending), "interrupt": pending[0] if pending else None,
            "final_answer": values.get("final_answer", ""), "outcome": values.get("outcome", ""),
            "steps": values.get("steps", 0), "usage": values.get("usage", [])}


def print_pause(info: dict, thread_id: str, printer=print) -> None:
    it = info["interrupt"]
    printer(f"\n  ⏸  PAUSA (thread_id={thread_id}): {it['question']}")
    printer(f"     Pedido por: {it['requested_by']}")
    for a in it["actions"]:
        printer(f"     Acción: {a['tool']}")
        printer(f"     Parámetros: {json.dumps(a['params'], ensure_ascii=False)}")


def export_mermaid(path: Path = ROOT / "docs" / "agent_graph.mmd") -> str:
    graph = build_graph(llm=_NoLLM(), tools=[])
    text = graph.get_graph().draw_mermaid()
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return text


class _NoLLM:
    """Sustituto para dibujar el grafo sin API key."""

    def bind_tools(self, _tools):
        return self


# -------------------------------------------------------------------- CLI --

def main() -> None:
    parser = argparse.ArgumentParser(description="Agente supervisado del estudio contable (PE4)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask", help="nueva consulta en un hilo (nuevo o existente)")
    a.add_argument("query")
    a.add_argument("--user", required=True)
    a.add_argument("--thread", required=True)
    a.add_argument("--max-steps", type=int, default=MAX_STEPS)
    a.add_argument("--model", default=MODEL)
    a.add_argument("--force-invalid-args", action="store_true", help="demo: corrompe el período de la 1.ª herramienta")
    r = sub.add_parser("resume", help="retoma un hilo pausado con la decisión de un socio")
    r.add_argument("--thread", required=True)
    r.add_argument("--approver", required=True)
    group = r.add_mutually_exclusive_group(required=True)
    group.add_argument("--approve", action="store_true")
    group.add_argument("--reject", action="store_true")
    r.add_argument("--reason", default="")
    r.add_argument("--model", default=MODEL)
    s = sub.add_parser("state", help="muestra el estado guardado de un hilo")
    s.add_argument("--thread", required=True)
    sub.add_parser("graph", help="exporta el grafo en Mermaid a docs/agent_graph.mmd")
    args = parser.parse_args()

    if args.cmd == "graph":
        print(export_mermaid())
        return

    checkpointer = open_checkpointer()
    if args.cmd == "state":
        graph = build_graph(llm=_NoLLM(), tools=[], checkpointer=checkpointer)
        snap = graph.get_state({"configurable": {"thread_id": args.thread}})
        v = snap.values
        print(json.dumps({"thread_id": args.thread, "user": v.get("user"), "steps": v.get("steps"),
                          "pending_approval": v.get("pending_approval"), "outcome": v.get("outcome"),
                          "messages": len(v.get("messages", [])), "next": list(snap.next)},
                         ensure_ascii=False, indent=2))
        return

    graph = build_graph(checkpointer=checkpointer, model=args.model)
    if args.cmd == "ask":
        print(f"> {args.user}: {args.query}")
        payload = new_turn(args.query, args.user, args.max_steps, args.force_invalid_args)
    else:
        decision = {"approved": args.approve, "approver": args.approver, "reason": args.reason}
        print(f"> retomando thread_id={args.thread} con la decisión {decision}")
        payload = Command(resume=decision)
    info = run_until_pause(graph, payload, args.thread)
    if info["interrupted"]:
        print_pause(info, args.thread)
        print(f"\n  Para seguir: python src/agent.py resume --thread {args.thread} --approver <socio> --approve|--reject")
    else:
        print(f"\n< agente: {info['final_answer']}")


if __name__ == "__main__":
    main()
