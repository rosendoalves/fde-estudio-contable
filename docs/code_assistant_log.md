# Bitácora del asistente de código (PE4)

Asistente usado: Claude Code (Claude Opus 5.5) en una sesión en la nube sobre este repositorio.

## Prompts usados para construir el servidor MCP

1. **Diseño del servidor sobre el sistema simulado.**
   "Armá un servidor MCP propio para el estudio contable sobre un sistema simulado en SQLite con los
   clientes ficticios de los legajos (Los Lapachos, Diseño Tafí, Norte Grande) y sus vencimientos de
   octubre y noviembre 2026. Necesito herramientas de lectura (clientes, estado de un cliente,
   vencimientos del período, proyección sin guardar) y de escritura (registrar la proyección y avisarle
   al cliente), con parámetros tipados con Pydantic. Los montos tienen que salir del cálculo
   determinístico sobre los CSV de ARCA, no del modelo."

2. **Descripciones para que el modelo elija bien y separación de la aprobación.**
   "Escribí las descripciones de cada herramienta diciendo si es LECTURA o ESCRITURA, qué devuelve y
   cuándo usarla. Las de escritura tienen que recibir quién pidió y qué socio aprobó, pero el modelo no
   puede completar `approved_by`: sacalo del esquema que ve el modelo y que lo complete el agente con
   el socio que aprobó en la pausa. El servidor tiene que volver a validar que sea socio."

3. **Script cliente de prueba.**
   "Hacé un script `mcp_client_demo.py` que levante el servidor por stdio, liste las herramientas con
   sus parámetros y si son de lectura o escritura, llame a `get_client_status` de Los Lapachos para
   octubre y muestre qué pasa con un CUIT con guiones y un período 2026-13."

## Error del asistente detectado y corregido

**Qué pasó.** El asistente escribió `server_params()` (cómo el agente lanza el servidor MCP) pasando
solo el comando y los argumentos. La prueba `test_write_pauses_and_resumes_after_restart` falló:
el agente decía "proyección registrada" (`projection_id: 2`), pero la base de la prueba seguía sin
proyección.

**Causa.** El cliente stdio del SDK de MCP no hereda todo el entorno del proceso padre, solo una lista
corta de variables seguras (`HOME`, `PATH`, ...). La variable `STUDIO_DB`, que apunta a la base de la
prueba (o de la corrida), no llegaba al servidor, que abría la base por defecto
`data/studio_system.db`. Es decir: el agente escribía en otra base que la que se estaba verificando.

**Corrección.** `server_params()` ahora pasa `STUDIO_DB` explícitamente en `env` (el SDK lo combina con
el entorno seguro por defecto). La prueba pasa y la base por defecto ya no se crea al correr los tests.
Lección: verificar el efecto de una escritura en el sistema, no solo el mensaje de éxito del agente.
Por eso `run_conversations.py` revisa la base después de cada conversación.

**Otro detalle encontrado.** La versión instalada del SDK es `mcp` 2.3, donde `FastMCP` (lo que
muestran la mayoría de los ejemplos, de la versión 1.x) se llama `MCPServer`
(`from mcp.server.mcpserver import MCPServer`). Se revisó la API instalada antes de escribir el
servidor y se fijó `mcp>=2.3,<3` en `requirements.txt`.
