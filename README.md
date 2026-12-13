# fde-estudio-contable

Motor LLM del proyecto **Estudio contable** (Coderhouse, Forward Deployed Engineer). PE2: motor base con validación estructurada. PE3: RAG con permisos por rol y búsqueda híbrida. **PE4: agente supervisado con LangGraph, servidor MCP propio y aprobación humana** (ver más abajo).

Toma los CSV de "Mis Comprobantes" de ARCA de un cliente y una consulta del contador, y devuelve una proyección validada de lo que el cliente va a pagar en el período: IVA, Ingresos Brutos, Tributo Económico Municipal (TEM) o cuota de monotributo. Nada sale al cliente sin aprobación de un socio (`requires_partner_approval` es siempre `true`).

## Cómo correrlo desde un clon limpio

```bash
git clone https://github.com/rosendoalves/fde-estudio-contable.git
cd fde-estudio-contable
python -m venv .venv && source .venv/bin/activate   # en Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env      # y completá ANTHROPIC_API_KEY
```

Una consulta:

```bash
python src/motor.py --client data/sample/client_ri --period 2026-10 \
  --query "Necesito la proyección de octubre para revisarla con el socio"
```

Los 5 casos de evaluación (3 normales, 1 confusa y 1 fuera de tema), con la tabla de métricas y la comparación contra el KPI del PE1:

```bash
python src/evaluate.py
```

Pruebas sin API key (un cliente falso simula al modelo):

```bash
python -m unittest discover tests
```

## Estructura

El código y los nombres de archivos están en inglés; comentarios y documentación, en castellano. `src/motor.py` conserva el nombre que pide la consigna.

```
docs/             # PE4: diagrama del grafo (agent_graph.mmd / .png) y bitácora del asistente de código
knowledge_base/   # PE3: documentos del estudio (ficticios), con encabezado de metadatos y roles
src/
  agent.py        # PE4: grafo LangGraph (decide / execute_tool / request_approval / respond) + CLI
  mcp_server.py   # PE4: servidor MCP propio (4 herramientas de lectura, 2 de escritura)
  mcp_client_demo.py  # PE4: script cliente que lista las herramientas y llama a una
  studio_system.py    # PE4: sistema del estudio SIMULADO (SQLite con datos ficticios)
  run_conversations.py  # PE4: las 5 conversaciones de ejemplo con traza y métricas
  rag.py          # PE3: ingest(), search() híbrida con filtro por rol, answer() con fuentes / requires_human
  rag_contract.py # PE3: User, SearchHit, Source, RagOutput (la Salida de la PE2 + sources)
  chunking.py     # PE3: limpieza y dos configuraciones de fragmentado (section / fixed)
  evaluate_rag.py # PE3: medición top-k, demo híbrida vs vectorial, 10 preguntas contra la API, resumen desde CSV
  motor.py        # motor: prompt -> API de Anthropic -> validación -> métricas, reintento y errores
  contract.py     # contrato de datos Pydantic: EngineInput y EngineOutput (la "Entrada" y "Salida" de la consigna)
  prompts/        # plantillas del prompt (system.txt y user.txt), separadas del código
  arca_csv.py     # lectura de los CSV de ARCA (punto y coma, coma decimal, USD con tipo de cambio)
  reference.py    # cálculo determinístico para medir la exactitud (criterio HU1: <= 1 %)
  evaluate.py     # corre los 5 casos de cases.json y compara con el KPI
data/sample/      # dos clientes FICTICIOS: monotributo y responsable inscripto
data/users.json   # PE3: usuarios ficticios y su rol (socio / auxiliar)
data/rag_questions.json  # PE3: las 10 preguntas de prueba con documento esperado y condición de aprobación
tests/            # pruebas offline del contrato, el reintento y los errores
results/          # CSV de cada corrida de evaluate.py
```

## Contrato de datos

**EngineInput (Entrada)**: `query` (5 a 2000 caracteres), `client_cuit` (11 dígitos), `period` (`AAAA-MM`), `regime` (enum `monotributo` | `responsable_inscripto`), `iibb_rate` (0 a 0,15), `tem_rate` (0 a 0,05), `monotributo_fee` (obligatoria si es monotributo), `category_cap` (opcional) y las listas de comprobantes `issued` y `received`. Cada comprobante valida que el tipo sea un código ARCA soportado y que los importes no sean negativos.

**EngineOutput (Salida)**: `status` (enum `ok` | `needs_clarification` | `out_of_scope`), `period`, `taxes` (IVA, IIBB, TEM, MONOTRIBUTO con `tax_base`, `rate` y `amount`), `total_due`, `revenue_last_12m`, `alerts`, `explanation` (20 a 1500 caracteres), `confidence` (0 a 1) y `requires_partner_approval` (siempre `true`). Además se valida que amount = tax_base x rate (tolerancia 1 %), que `total_due` sea la suma de los impuestos y que un status distinto de `ok` no traiga números.

## Comportamiento ante fallas

- **Entrada inválida**: no se llama a la API; se devuelve `error.kind = "input_validation"` con los campos que fallaron.
- **Salida inválida**: se registra en el log qué campos fallaron, se le devuelve el error al modelo y se reintenta **una vez**. Si vuelve a fallar: `error.kind = "output_validation"`.
- **Errores de la API** (key inválida, modelo inexistente, 429, 5xx, sin conexión): el SDK reintenta 2 veces los transitorios y después el motor devuelve `error.kind = "api"` con el motivo.
- **Rechazo del modelo**: `error.kind = "refusal"`. En Opus y Sonnet 5.5 está activado el fallback del lado del servidor (`fallbacks="default"`).

Cada resultado trae `metrics`: modelo, intentos, tokens de entrada y salida (de `usage`), costo en USD con los precios publicados, latencia en ms y los `request_id`.

## Datos

Los CSV de `data/sample/` son **ficticios**: se generaron a partir del formato real de ARCA, con CUIT, DNI, nombres y códigos de autorización reemplazados. Las alícuotas y la cuota de monotributo son parámetros ficticios del curso y hay que validarlos con el estudio. Los datos reales de clientes van en `data/real/`, que está en `.gitignore`.

## PE3: RAG con permisos y búsqueda híbrida

El motor ahora responde consultas con los documentos del estudio (`knowledge_base/`): tablas de alícuotas y topes **versionadas** (número de versión, fecha de vigencia y responsable), procedimientos de DDJJ, políticas internas, **legajos de cada cliente** y documentos **restringidos a socios** (honorarios, actas, el legajo de un cliente con un plan de pagos). Todo es ficticio y anonimizado.

Equivalencias con la consigna (el código va en inglés): `ingestar()` → `rag.ingest()`, `buscar(consulta, usuario, k)` → `rag.search(query, user, k)`, `responder(entrada)` → `rag.answer(entrada, user)`; campos `documento`, `fragmento_id`, `texto`, `puntaje` → `document`, `chunk_id`, `text`, `score`; `fuentes` → `sources`; `requiere_humano` → `requires_human`.

```bash
python src/rag.py ingest                                   # un comando: lee, limpia, fragmenta y guarda en ChromaDB (.chroma/)
python src/rag.py show-chunk "iibb_tucuman_rates::section::001"   # metadatos de un fragmento
python src/rag.py search --user lucia --compare "NAES 477461"     # vectorial vs híbrida
python src/rag.py ask --user nicolas "¿Cuánto paga de honorarios mensuales Ferretería Los Lapachos?"
python src/rag.py ask --user lucia   "¿Cuánto paga de honorarios mensuales Ferretería Los Lapachos?"  # -> requires_human
python src/rag.py ask --user mercedes --client-dir data/sample/client_norte_grande "¿Qué plan de pagos tiene vigente con ARCA?"
python src/evaluate_rag.py topk          # medición top-k con los dos fragmentados (sin API)
python src/evaluate_rag.py demo          # consultas donde la híbrida acierta y la vectorial falla
python src/evaluate_rag.py answers [--model claude-haiku-5-5]   # 10 preguntas + 2 accesos denegados -> results/*.csv
python src/evaluate_rag.py summary results/<archivo>.csv          # promedios y KPI recalculados desde el CSV
```

La primera vez, ChromaDB descarga su modelo de embeddings local (all-MiniLM-L6-v2, ~80 MB, ONNX): los documentos del estudio no salen de la máquina para generar embeddings.

**Cómo funciona**

- **Ingesta**: cada documento tiene un encabezado con `doc_id`, `roles`, `client`, `version`, `effective_date` y `owner`. Cada fragmento se guarda con `document`, `section`, `roles`, un booleano por rol (`role_socio`, `role_auxiliar`) y `client` (`all` o el CUIT del cliente).
- **Permisos antes de buscar (rol y cliente)**: el estudio atiende a varios clientes, así que `search()` pasa a ChromaDB `where={"$and": [{"role_<rol>": True}, {"client": {"$in": ["all", <CUIT del cliente en contexto>]}}]}`, tanto en la consulta vectorial como al traer el corpus de BM25. El CUIT sale de la Entrada de la PE2 (`client_cuit`). Un documento restringido nunca entra a los candidatos de un auxiliar y el legajo de un cliente nunca aparece cuando se consulta por otro; sin cliente en contexto solo se ve lo general.
- **Búsqueda híbrida**: ranking vectorial (similitud coseno) + ranking BM25 (tokens sin acentos que conservan códigos como `477461`, `F.2002` o `P-884512`), fusionados con Reciprocal Rank Fusion (k = 60). BM25 solo aporta fragmentos con al menos 30 % del mejor puntaje, para que palabras comunes no metan ruido.
- **Respuesta con fuentes**: el modelo solo ve los fragmentos recuperados y devuelve los `source_ids` que usó; el código arma `sources` desde lo recuperado y rechaza (con un reintento) cualquier fuente que no se haya recuperado o una respuesta sin fuentes. Si no hay evidencia, `requires_human = true`.

## PE4: agente supervisado (LangGraph + MCP + aprobación humana)

El agente decide en cada paso si **busca en los documentos** (`search_documents`, el RAG de la PE3, con el filtro por rol y cliente), **consulta el sistema del estudio** (herramientas de lectura del servidor MCP) o **propone una acción de escritura**. Antes de escribir se pausa con `interrupt()` y espera la decisión de un socio.

![Grafo del agente](docs/agent_graph.png)

```bash
python src/rag.py ingest                     # una vez: índice del RAG (PE3)
python src/studio_system.py seed --reset     # sistema simulado: data/studio_system.db (ficticio)
python src/mcp_client_demo.py                # lista las herramientas del servidor MCP y llama a una
python src/agent.py graph                    # exporta el grafo a docs/agent_graph.mmd (Mermaid)

# Consulta
python src/agent.py ask --user lucia --thread demo-1 "¿Qué le vence a Los Lapachos en octubre?"
# Acción: se pausa y el proceso termina; se retoma después (otro proceso) con el mismo thread_id
python src/agent.py ask --user lucia --thread demo-2 "Registrá la proyección de octubre de Los Lapachos"
python src/agent.py state  --thread demo-2
python src/agent.py resume --thread demo-2 --approver nicolas --approve
python src/agent.py resume --thread demo-3 --approver mercedes --reject --reason "Faltan las NC"

python src/run_conversations.py run [--model claude-haiku-5-5]   # C1-C5 + caso forzado -> results/
python src/run_conversations.py summary results/agent_runs_*.csv  # promedios y KPI desde los CSV
```

**Grafo y estado** (`src/agent.py`). Estado: `messages`, `user`, `steps` y `pending_approval` (mensajes, usuario, pasos y pendiente_aprobacion de la consigna), más la decisión humana, el resultado, la traza y el uso de tokens. Nodos: `decide` (el modelo elige herramienta o responde), `execute_tool`, `request_approval` y `respond`. El bucle decide → ejecutar → decide termina cuando el modelo responde o al llegar a `max_steps` (6 por defecto, `AGENT_MAX_STEPS` o `--max-steps`); en ese caso cierra con un mensaje que dice hasta dónde llegó.

**Estado persistente.** Checkpointer `SqliteSaver` en `data/agent_checkpoints.sqlite`: una conversación pausada esperando aprobación sobrevive al cierre del proceso y se retoma con el mismo `thread_id`; las repreguntas en el mismo hilo conservan el contexto.

**Aprobación humana.** `register_projection` y `send_projection_to_client` escriben en el sistema, así que el grafo se pausa mostrando la acción y sus parámetros. Solo un socio puede aprobar (si aprueba un auxiliar, cuenta como rechazo). Aprobada: se ejecuta con `approved_by` = el socio. Rechazada: no se ejecuta y el agente informa el motivo. El modelo nunca ve los parámetros `requested_by` ni `approved_by` (los completa el agente), y el servidor MCP vuelve a verificar que `approved_by` sea un socio.

**Servidor MCP** (`src/mcp_server.py`, SDK `mcp` 2.x, transporte stdio). Lectura: `list_clients`, `get_client_status`, `list_due_obligations`, `preview_projection`. Escritura: `register_projection`, `send_projection_to_client`. Parámetros tipados con Pydantic (CUIT de 11 dígitos, período `AAAA-MM`, estado enum, mensaje de 20 a 600 caracteres); un parámetro inválido vuelve como error con el campo que falló y el agente lo corrige una vez. Los montos los calcula el código (`reference.compute` sobre los CSV de ARCA), nunca el modelo.

**Sistema simulado** (`src/studio_system.py`). SQLite con los 3 clientes ficticios de los legajos, sus vencimientos de octubre y noviembre 2026 (calendario de `knowledge_base/procedures/due_dates_2026.md`), proyecciones registradas, bandeja de salida simulada y bitácora de auditoría de cada escritura. En la PE5 se reemplaza por la integración real sin cambiar el contrato del servidor MCP.
