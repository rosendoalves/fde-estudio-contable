"""Servidor MCP propio del estudio contable (PE4).

Expone el sistema del estudio (simulado en SQLite, ver studio_system.py) como herramientas MCP
con parámetros tipados. Las descripciones están escritas para que el modelo elija bien:
dicen QUÉ devuelve cada herramienta, CUÁNDO usarla y si ESCRIBE en el sistema.

  Lectura:   list_clients, get_client_status, list_due_obligations, preview_projection
  Escritura: register_projection, send_projection_to_client  (el agente pide aprobación humana antes)

Las herramientas de escritura reciben `approved_by`: el agente lo completa con el socio que aprobó
en la pausa de human-in-the-loop (el modelo nunca lo ve ni lo puede inventar) y el servidor vuelve a
verificar que sea un socio. Es una segunda barrera: aunque alguien llame al servidor sin pasar por el
agente, una escritura sin socio se rechaza.

PE5: desde esta entrega las herramientas leen y escriben en el ERP legacy del estudio (OAuth2 con
scopes mínimos + adaptador de datos sucios). El contrato (nombres, parámetros y respuestas) no cambió.
Con STUDIO_BACKEND=sqlite vuelve a usar el sistema simulado de la PE4.

Transporte stdio:  python src/mcp_server.py
Probarlo:          python src/mcp_client_demo.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Annotated, Literal, Optional

import functools
import logging

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

sys.path.insert(0, str(Path(__file__).parent))
from contract import CUIT_PATTERN, PERIOD_PATTERN  # noqa: E402

# PE5: el mismo contrato MCP sobre dos backends intercambiables.
#   legacy  -> ERP legacy vía OAuth2 + adaptador (src/legacy_backend.py)   [por defecto desde la PE5]
#   sqlite  -> sistema simulado de la PE4 (src/studio_system.py)
BACKEND = os.getenv("STUDIO_BACKEND", "legacy")
if BACKEND == "sqlite":
    import studio_system as system  # noqa: E402
else:
    import legacy_backend as system  # noqa: E402

WRITE_TOOLS = {"register_projection", "send_projection_to_client"}

Cuit = Annotated[str, Field(pattern=CUIT_PATTERN, description="CUIT del cliente, 11 dígitos sin guiones. "
                                                                "Ej.: 30777777771")]
Period = Annotated[str, Field(pattern=PERIOD_PATTERN, description="Período fiscal AAAA-MM. Ej.: 2026-10")]
UserId = Annotated[str, Field(min_length=1, max_length=40, description="id del usuario del estudio "
                                                                        "(ej.: lucia, nicolas)")]

# PE6: sin el log INFO de cada pedido HTTP al ERP (ensuciaba la salida de las corridas)
for _name in ("httpx", "httpx2"):
    logging.getLogger(_name).setLevel(logging.WARNING)

mcp = MCPServer(
    "estudio-contable",
    instructions="Sistema del estudio contable (datos ficticios). Las herramientas de lectura no cambian nada. "
                 "register_projection y send_projection_to_client escriben y requieren aprobación de un socio.",
)

def business_errors(fn):
    """PE5: los errores de negocio (StudioError) llegan al modelo con su texto.

    Sin esto, el SDK de MCP trata cualquier excepción que no sea ToolError como una caída y al modelo
    solo le llega "Error executing tool <nombre>" (así pasaba en la PE4). Con ToolError el modelo lee
    el motivo (cliente inexistente, falta registrar la proyección, sistema del estudio caído...).
    """
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except system.StudioError as err:
            raise ToolError(str(err)) from err
    return wrapper


READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)


@mcp.tool(annotations=READ)
@business_errors
def list_clients() -> list[dict]:
    """LECTURA. Lista los clientes del estudio: CUIT, razón social, régimen (monotributo o
    responsable_inscripto), auxiliar asignado y si ya tiene los CSV de ARCA descargados.
    Usala para encontrar el CUIT de un cliente cuando el usuario lo nombra por su nombre."""
    return system.list_clients()


@mcp.tool(annotations=READ)
@business_errors
def get_client_status(client_cuit: Cuit, period: Period) -> dict:
    """LECTURA. Estado de UN cliente en un período: sus vencimientos (impuesto, fecha, estado
    pendiente/proyectada/presentada, monto proyectado), la última proyección registrada y cuántos
    avisos se le enviaron. Usala para preguntas como "¿qué le vence a X?" o "¿ya se le avisó a X?"."""
    return system.get_client_status(client_cuit, period)


@mcp.tool(annotations=READ)
@business_errors
def list_due_obligations(
    period: Period,
    status: Annotated[Optional[Literal["pendiente", "proyectada", "presentada"]],
                      Field(description="Filtra por estado. Omitilo para traer todos.")] = None,
) -> list[dict]:
    """LECTURA. Vencimientos de TODOS los clientes en un período, ordenados por fecha. Usala para
    preguntas generales como "¿qué vence en noviembre?" o "¿qué está pendiente de octubre?"."""
    return system.list_due_obligations(period, status)


@mcp.tool(annotations=READ)
@business_errors
def preview_projection(client_cuit: Cuit, period: Period) -> dict:
    """LECTURA. Calcula (sin guardar nada) la proyección de impuestos de un cliente para un período
    a partir de sus CSV de ARCA: base de ventas, IVA / IIBB / TEM o cuota de monotributo, total y
    facturación de los últimos 12 meses. Usala antes de registrar o para mostrar números al usuario."""
    return system.preview_projection(client_cuit, period)


@mcp.tool(annotations=WRITE)
@business_errors
def register_projection(client_cuit: Cuit, period: Period, requested_by: UserId, approved_by: UserId) -> dict:
    """ESCRITURA (requiere aprobación de un socio). Registra en el sistema la proyección del período
    calculada desde los CSV de ARCA y pasa los vencimientos a estado 'proyectada' con su monto.
    No envía nada al cliente. requested_by = usuario que hace el pedido."""
    return system.register_projection(client_cuit, period, requested_by, approved_by)


@mcp.tool(annotations=WRITE)
@business_errors
def send_projection_to_client(
    client_cuit: Cuit,
    period: Period,
    message: Annotated[str, Field(min_length=20, max_length=600,
                                  description="Texto breve y cordial para el cliente, sin montos inventados: "
                                              "el sistema adjunta el total registrado.")],
    requested_by: UserId,
    approved_by: UserId,
) -> dict:
    """ESCRITURA (requiere aprobación de un socio). Envía al cliente (bandeja de salida simulada) el aviso
    con la proyección YA REGISTRADA del período. Si no hay proyección registrada, falla: primero usá
    register_projection. requested_by = usuario que hace el pedido."""
    return system.send_projection_to_client(client_cuit, period, message, requested_by, approved_by)


if __name__ == "__main__":
    mcp.run("stdio")
