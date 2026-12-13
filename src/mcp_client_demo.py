"""Script cliente que prueba el servidor MCP (PE4).

Levanta src/mcp_server.py como subproceso (stdio), lista sus herramientas con sus parámetros
tipados, llama a una de lectura y muestra qué pasa con parámetros inválidos.

Uso:
    python src/mcp_client_demo.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import Client
from mcp.client.stdio import StdioServerParameters

SERVER = Path(__file__).resolve().parent / "mcp_server.py"


def server_params() -> StdioServerParameters:
    # El cliente stdio de MCP NO hereda todo el entorno (solo HOME, PATH, etc.): hay que pasarle
    # explícitamente STUDIO_DB (y LEGACY_*), si no el servidor abre la base por defecto y no la que se está usando.
    # PE5: también la configuración del backend y del ERP legacy (STUDIO_BACKEND, LEGACY_*).
    env = {k: v for k, v in os.environ.items() if k.startswith(("STUDIO_", "LEGACY_"))}
    return StdioServerParameters(command=sys.executable, args=[str(SERVER)], env=env or None)


def type_of(spec: dict) -> str:
    """Tipo legible de un parámetro del JSON Schema (incluye enums y opcionales)."""
    options = spec.get("anyOf", [spec])
    names = ["|".join(o["enum"]) if "enum" in o else o.get("type", "any") for o in options]
    return " | ".join(n for n in names if n != "null")


def result_text(result) -> str:
    return "\n".join(getattr(c, "text", "") for c in result.content)


async def main() -> None:
    async with Client(server_params()) as client:
        tools = (await client.list_tools()).tools
        print(f"Servidor MCP '{client.server_info.name}': {len(tools)} herramientas\n")
        for t in tools:
            kind = "lectura" if t.annotations and t.annotations.read_only_hint else "ESCRITURA"
            params = ", ".join(
                f"{name}: {type_of(spec)}{' (opcional)' if name not in t.input_schema.get('required', []) else ''}"
                for name, spec in t.input_schema.get("properties", {}).items())
            print(f"- {t.name} [{kind}] ({params})")
            print(f"    {' '.join(line.strip() for line in t.description.splitlines())}")

        print("\n>>> call_tool('get_client_status', {'client_cuit': '30777777771', 'period': '2026-10'})")
        result = await client.call_tool("get_client_status", {"client_cuit": "30777777771", "period": "2026-10"})
        print(f"isError={result.is_error}")
        print(json.dumps(json.loads(result_text(result)), ensure_ascii=False, indent=2))

        print("\n>>> call_tool('preview_projection', {'client_cuit': '30-77777777-1', 'period': '2026-13'})"
              "  # parámetros inválidos")
        result = await client.call_tool("preview_projection", {"client_cuit": "30-77777777-1", "period": "2026-13"})
        print(f"isError={result.is_error}")
        print(result_text(result)[:800])


if __name__ == "__main__":
    asyncio.run(main())
