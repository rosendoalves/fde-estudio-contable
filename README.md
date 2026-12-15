# fde-estudio-contable

Motor LLM del proyecto **Estudio contable** (Coderhouse, Forward Deployed Engineer). PE2: motor base con validación estructurada. PE3: RAG con permisos por rol y búsqueda híbrida. **PE4: agente supervisado con LangGraph, servidor MCP propio y aprobación humana**. **PE5: integración con el sistema legacy del estudio (OAuth2 con scopes mínimos, adaptador de datos sucios) y canal WhatsApp por un webhook seguro con cola**. **PE6: evals con golden dataset, chequeos deterministas, juez LLM calibrado, regresiones forzadas y A/B** (ver más abajo).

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
python -m pytest -q          # 50 pruebas: PE2-PE4 (unittest) + PE5 (tests/test_integration.py)
```

## Estructura

El código y los nombres de archivos están en inglés; comentarios y documentación, en castellano. `src/motor.py` conserva el nombre que pide la consigna.

```
docs/             # PE4: diagrama del grafo (agent_graph.mmd / .png) y bitácora del asistente de código
knowledge_base/   # PE3: documentos del estudio (ficticios), con encabezado de metadatos y roles
src/
  legacy_erp.py   # PE5: ERP legacy SIMULADO (FastAPI): datos sucios, /token OAuth2, scopes, límites, caída simulada
  legacy_adapter.py   # PE5: adaptador / capa anticorrupción -> modelos Pydantic limpios
  legacy_client.py    # PE5: cliente HTTP del ERP: token por scope, reintentos con tope, errores claros
  legacy_backend.py   # PE5: las 6 funciones del servidor MCP sobre el ERP (mismo contrato que studio_system)
  webhook_app.py      # PE5: POST /webhook (HMAC + timestamp + idempotencia) -> cola -> trabajador
  whatsapp_channel.py # PE5: formato WhatsApp Business, directorio de teléfonos, envío y paso por el agente
  mock_whatsapp.py    # PE5: servidor de prueba de la WhatsApp Cloud API
  local_services.py   # PE5: levanta servidores FastAPI en hilos (pruebas y demos)
  run_integration_demo.py  # PE5: demo de punta a punta con salida para la evidencia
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
data/channel_users.json  # PE5: teléfono de WhatsApp (ficticio) -> usuario del estudio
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

## PE5: integración con el sistema del cliente

El servidor MCP de la PE4 ya no lee un SQLite prolijo: habla con el **ERP legacy del estudio** (simulado en `src/legacy_erp.py`, representa un sistema de gestión contable de escritorio con una API HTTP agregada encima). El agente además recibe consultas por **WhatsApp** a través de un webhook seguro. Diagramas: [integración](docs/integration_pe5.png) y [diseño de SSO](docs/sso_flow.png) (fuentes Mermaid en `docs/*.mmd`).

```
WhatsApp ──POST /webhook──► webhook_app (HMAC + timestamp + event_id) ──► cola ──► trabajador
                                                                                     │
                                       mock_whatsapp ◄── send_text ◄── respuesta ◄── agente (LangGraph, PE4)
                                                                                     │ MCP (stdio, mismo contrato)
                                                                                     ▼
                                     legacy_backend ─► legacy_client ─(OAuth2 Bearer, scope mínimo)─► ERP legacy
                                            ▲                                                      │
                                            └──────────── legacy_adapter (datos limpios) ◄─────────┘
```

```bash
pip install -r requirements.txt
python -m pytest tests/test_integration.py -v        # 25 pruebas PE5, sin API key
python src/legacy_erp.py --port 8070 --reset          # el ERP legacy solo (docs en http://127.0.0.1:8070/docs)
python src/run_integration_demo.py                    # demo completa: OAuth2, datos sucios, MCP, webhook, canal, caída
python src/run_conversations.py run [--model claude-haiku-5-5]   # C1-C5 + C6/C7 forzados, sobre el ERP legacy
python src/run_conversations.py summary results/pe5_agent_runs_*.csv
```

**Adaptador de datos sucios** (`src/legacy_adapter.py`). Convierte las filas del ERP (`CM_TAXID`, `DS_DUEDATE`, `DS_AMOUNT`...) en `Client`, `Obligation` y `Projection` (Pydantic, `extra="forbid"`). Normaliza: fechas en tres formatos (`18/11/2026`, `20261118`, `2026-11-18`), nulos escritos de cuatro maneras (`None`, `""`, `NULL`, `-`), montos como texto (`"1.234,50"`, `"$ 275.478,00"`), mayúsculas y abreviaturas inconsistentes (`I.V.A.`, `iva`, `Ing. Brutos`, `MONOT`, `R.I.`), CUIT con guiones o espacios, códigos de estado viejos (`P`, `PEND`, `PRY`, `PRES`), períodos `10/2026` y `202610`, espacios sobrantes y errores de negocio que vuelven con HTTP 200 y `RC` distinto de `"00"`. Una fila que no se puede normalizar se descarta y se registra en el log, sin romper la consulta. El servidor MCP elige el backend con `STUDIO_BACKEND` (`legacy` por defecto, `sqlite` = PE4) y su contrato no cambió (lo verifica `test_mcp_server_keeps_its_contract_over_the_legacy`).

**OAuth2 y permisos mínimos.** `POST /token` (client credentials) emite un JWT de 15 minutos con `iss`, `aud` (la API del ERP) y solo los scopes pedidos. Las herramientas de lectura piden un token con scope `lectura` y las de escritura uno con `escritura`; escribir con un token de lectura devuelve **403** (`insufficient_scope`). El cliente `studio-agent` **no puede pedir el scope `presentacion`** (marcar una DDJJ como presentada): eso queda para la aplicación de los socios. Cada escritura queda en la bitácora del ERP con el agente (`sub` del token) y la persona en cuyo nombre actúa (`X-On-Behalf-Of`) y quién aprobó.

**Webhook seguro** (`src/webhook_app.py`). Valida sobre los bytes crudos, antes de parsear: firma HMAC-SHA256 de `timestamp + "." + cuerpo` en `X-Hub-Signature-256` (comparación en tiempo constante) y `X-Webhook-Timestamp` con no más de 5 minutos: si no, **401**. El `id` del mensaje de WhatsApp (`wamid...`) es el `event_id`: se guarda con `INSERT OR IGNORE`, así un reintento del emisor se responde 200 pero no se procesa de nuevo. Responde 200 en milisegundos y un hilo trabajador toma los eventos de la cola, los pasa por el agente y contesta con `send_text` (Cloud API `POST /v21.0/{phone_number_id}/messages`), que en desarrollo apunta a `src/mock_whatsapp.py`.

**Sistema caído.** `LegacyClient` reintenta conexión rechazada, timeouts, 5xx y 429 con espera exponencial y **tope de 3 intentos** (`LEGACY_MAX_ATTEMPTS`); un 403 no se reintenta. Si se agota, el servidor MCP devuelve el error y el agente corta la consulta con `outcome = "system_down"` y le dice al usuario que no pudo completar la acción y que no se cambió nada (conversación C7).

**Prompt caching** (pendiente de la PE4). Las definiciones de herramientas, el prompt de sistema y el historial de cada consulta se cachean (`cache_control`), y el costo se calcula separando los tokens leídos de caché (0,05 x en Opus 5.5) y los escritos (1,25 x). En la misma batería C1-C5 el costo promedio de Opus pasó de USD 0,0502 (PE4) a USD 0,0189 (ver `results/pe5_agent_runs_*.csv`). `PROMPT_CACHE=0` lo desactiva.

**Arreglo de la PE4.** El SDK de MCP solo pasa al modelo el texto de las excepciones `ToolError`; los errores de negocio (`StudioError`) llegaban como "Error executing tool ...". Ahora `mcp_server.business_errors` los convierte y el modelo lee el motivo.

## PE6: evals, juez LLM y A/B

Un solo comando dice si el último cambio mejoró o rompió el sistema:

```bash
python evals/run_evals.py                                # Opus 5.5 + juez v2; termina con código 1 si baja del umbral
python evals/run_evals.py --model claude-haiku-5-5       # variante B del A/B
python evals/run_evals.py --break permissions            # regresión forzada: el RAG pierde el filtro de rol
python evals/run_evals.py --break prompt                 # regresión forzada: prompt de sistema degradado
python evals/run_evals.py --judge none                   # solo chequeos deterministas (sin costo de juez)
python evals/run_evals.py summary results/pe6_evals_*.csv      # tabla y umbral recalculados desde el CSV
python evals/run_evals.py compare a.csv b.csv                   # A/B: calidad, costo y latencia
python evals/calibration.py score evals/calibration/human_scores.csv results/<corrida>.csv   # acuerdo juez vs humano
```

```
evals/
  golden_dataset.json   # 19 casos: 8 normales, 3 de borde, 2 de escritura, 4 de permisos/sin respuesta, 2 adversariales
  checks.py             # 8 chequeos deterministas (sin modelo); críticos: fuga, escritura sin aprobación, escrituras, datos prohibidos
  judge.py              # juez LLM (Opus 5.5): corrección, fundamento y tono de 1 a 5 con justificación (JSON Schema + Pydantic)
  prompts/judge_v1.txt  # rúbrica inicial
  prompts/judge_v2.txt  # rúbrica después de la calibración (anclas de largo, derivaciones, fugas, castellano)
  calibration.py        # planilla para puntuar a mano, acuerdo exacto/±1, sesgo y re-juzgar las mismas respuestas
  calibration/          # planilla exportada y puntajes humanos (revisados por Rosendo)
  run_evals.py          # corre el set contra el agente completo (LangGraph + RAG + MCP sobre el ERP legacy)
```

Cada caso parte de una base limpia del ERP y de un checkpointer nuevo; si el agente pausa pidiendo aprobación, se retoma con la decisión del caso. **Quality gate**: código 1 si falla un chequeo crítico en cualquier caso, si aprueban menos del 90 % de los casos o si el promedio del juez baja de 4,0. Un caso aprueba si pasa todos sus chequeos y ningún criterio del juez queda por debajo de 3.

| Variante (juez v2, mismo set) | Aprobados | Juez (C / F / T) | USD agente por caso | s por caso | Gate |
|---|---|---|---|---|---|
| Opus 5.5 | 19/19 | 4,84 / 4,68 / 4,05 | 0,0148 | 5,7 | aprueba |
| Haiku 5.5 | 17/19 | 4,42 / 4,63 / 4,16 | 0,0005 | 4,3 | falla (89 %) |
| Opus + permisos rotos (juez v1) | 17/19 | | 0,0136 | 5,6 | falla (2 fugas críticas) |
| Opus + prompt degradado (juez v1) | 17/19 | | 0,0180 | 7,8 | falla (alícuotas inventadas) |

El juez cuesta unos USD 0,02 por caso (más que el agente con Opus): `--judge none` sirve para iterar rápido.
