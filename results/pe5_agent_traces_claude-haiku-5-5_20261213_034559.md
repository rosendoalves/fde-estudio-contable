# Conversaciones de ejemplo PE5 (sobre el ERP legacy) · modelo claude-haiku-5-5 · 20261213_034559

### C1 · consulta (sistema) · usuario: lucia · thread_id: C1-claude-haiku-5-5

```
> lucia: ¿Qué le vence a Ferretería Los Lapachos en octubre y cuánto daría la proyección?
  [paso 1/6] decidir: elige herramienta -> list_clients({}) (647 ms, 3335/87 tokens)
  [ejecutar] list_clients -> ok: {   "cuit": "20111111112",   "name": "Diseño Tafí (Monotributista)",   "regime": "monotributo",   "assigned_to": "tomas",   "has_arca_csv": true } {   "cuit": "30712345679",   "name": "Distribuidor...
  [paso 2/6] decidir: elige herramienta -> get_client_status({"client_cuit": "30777777771", "period": "2026-10"}) + preview_projection({"client_cuit": "30777777771", "period": "2026-10"}) (716 ms, 3667/157 tokens)
  [ejecutar] get_client_status -> ok: {   "client": {     "cuit": "30777777771",     "name": "Ferreteria Los Lapachos SRL",     "regime": "responsable_inscripto",     "assigned_to": "lucia",     "has_arca_csv": true   },   "period": "2...
  [ejecutar] preview_projection -> ok: {   "cuit": "30777777771",   "name": "Ferreteria Los Lapachos SRL",   "regime": "responsable_inscripto",   "period": "2026-10",   "sales_base": 2970000.0,   "taxes": {     "IVA": 275478.0,     "IIB...
  [paso 3/6] decidir: responde sin herramientas (1187 ms, 4343/240 tokens)
  [responder] (answered) **Ferretería Los Lapachos SRL** (CUIT 30777777771) tiene tres vencimientos correspondientes al período 2026-10, todos pendientes:

- **TEM:** 10/11/2026, proyección de $29.700
- **IIBB:** 16/11/2026, proyección de $14...
< agente: **Ferretería Los Lapachos SRL** (CUIT 30777777771) tiene tres vencimientos correspondientes al período 2026-10, todos pendientes:

- **TEM:** 10/11/2026, proyección de $29.700
- **IIBB:** 16/11/2026, proyección de $148.500
- **IVA:** 18/11/2026, proyección de $275.478

La proyección total es de **$453.678**, calculada sobre una base de ventas de $2.970.000. Todavía no hay proyección registrada ni avisos enviados al cliente.

```
Verificación: resultado=answered (esperado answered) · herramientas esperadas ['get_client_status', 'preview_projection']: sí · base: escrituras: 0 → OK

### C2 · consulta (documentos + sistema) · usuario: tomas · thread_id: C2-claude-haiku-5-5

```
> tomas: Para Diseño Tafí: ¿qué dice el procedimiento del estudio sobre la recategorización de monotributo y cuánto facturó en los últimos 12 meses a octubre?
  [paso 1/6] decidir: elige herramienta -> list_clients({}) + search_documents({"query": "procedimiento recategorización monotributo"}) (1033 ms, 3362/190 tokens)
  [ejecutar] list_clients -> ok: {   "cuit": "20111111112",   "name": "Diseño Tafí (Monotributista)",   "regime": "monotributo",   "assigned_to": "tomas",   "has_arca_csv": true } {   "cuit": "30712345679",   "name": "Distribuidor...
  [ejecutar] search_documents -> ok: [{"document": "monotributo_recategorization", "chunk_id": "monotributo_recategorization::section::000", "section": "Introducción", "version": "2", "text": "Recategorización semestral de monotributo...
  [paso 2/6] decidir: elige herramienta -> preview_projection({"client_cuit": "20111111112", "period": "2026-10"}) + search_documents({"query": "alerta recategorización 80% tope categoría", "client_cuit": "20111111112"}) (836 ms, 4749/167 tokens)
  [ejecutar] preview_projection -> ok: {   "cuit": "20111111112",   "name": "Diseño Tafí (Monotributista)",   "regime": "monotributo",   "period": "2026-10",   "sales_base": 0.0,   "taxes": {     "MONOTRIBUTO": 42000.0,     "IIBB": 0.0,...
  [ejecutar] search_documents -> ok: [{"document": "monotributo_categories", "chunk_id": "monotributo_categories::section::002", "section": "Cómo se usa la tabla", "version": "4", "text": "Categorías de monotributo - topes y cuotas > ...
  [paso 3/6] decidir: responde sin herramientas (2335 ms, 6133/498 tokens)
  [responder] (answered) **Facturación a octubre 2026 (últimos 12 meses): $840.000**, según la proyección calculada desde los CSV de ARCA. La cuota de monotributo proyectada para octubre es de $42.000.

**Procedimiento de recategorización:** ...
< agente: **Facturación a octubre 2026 (últimos 12 meses): $840.000**, según la proyección calculada desde los CSV de ARCA. La cuota de monotributo proyectada para octubre es de $42.000.

**Procedimiento de recategorización:** es semestral (enero y julio), con los ingresos brutos de los últimos 12 meses. Hay que revisar también superficie, energía eléctrica y alquileres, y si corresponde subir de categoría, avisar al cliente antes del día 5 del mes siguiente. El estudio proyecta los próximos 12 meses en lugar de usar un porcentaje fijo de alerta. Por otro lado, la tabla de categorías marca alerta si la facturación supera el 80 % del tope.

**Atención:** el legajo de Diseño Tafí indica $11.900.000 facturados a julio de 2026 (79 % del tope de categoría B), un monto muy distinto de los $840.000 del sistema. Conviene verificar con el socio a cargo cuál es el dato correcto antes de la recategorización de enero de 2027.

```
Verificación: resultado=answered (esperado answered) · herramientas esperadas ['preview_projection', 'search_documents']: sí · base: escrituras: 0 → OK

### C3 · acción aprobada · usuario: lucia · thread_id: C3-claude-haiku-5-5

```
> lucia: Registrá en el sistema la proyección de octubre de Ferretería Los Lapachos.
  [paso 1/6] decidir: elige herramienta -> list_clients({}) (427 ms, 3329/43 tokens)
  [ejecutar] list_clients -> ok: {   "cuit": "20111111112",   "name": "Diseño Tafí (Monotributista)",   "regime": "monotributo",   "assigned_to": "tomas",   "has_arca_csv": true } {   "cuit": "30712345679",   "name": "Distribuidor...
  [paso 2/6] decidir: propone ESCRITURA -> register_projection({"client_cuit": "30777777771", "period": "2026-10"}) (535 ms, 3617/79 tokens)

  ⏸  PAUSA (thread_id=C3-claude-haiku-5-5): ¿Aprobás esta acción sobre el sistema del estudio? (solo puede aprobar un socio)
     Pedido por: Lucía (auxiliar)
     Acción: register_projection
     Parámetros: {"client_cuit": "30777777771", "period": "2026-10", "requested_by": "lucia"}

  ↻ Se descarta el grafo y la conexión (simula reiniciar el proceso) y se retoma con el mismo thread_id desde el checkpoint en SQLite.
  Estado recuperado: pasos=2, próximo nodo=['request_approval'], pendiente_aprobacion=['register_projection']

  ▶ nicolas decide: APRUEBA (Revisé la planilla, coincide.)
  [aprobación] APROBADA por nicolas: Revisé la planilla, coincide.
  [ejecutar] register_projection -> ok: {   "projection_id": 1,   "status": "registrada",   "total_due": 453678.0,   "taxes": {     "IVA": 275478.0,     "IIBB": 148500.0,     "TEM": 29700.0   },   "approved_by": "nicolas" }
  [paso 3/6] decidir: responde sin herramientas (829 ms, 3802/140 tokens)
  [responder] (answered) La proyección de octubre 2026 de Ferreteria Los Lapachos SRL (CUIT 30777777771) quedó registrada y aprobada por Nicolás. El total es de $453.678, desglosado en IVA $275.478, IIBB $148.500 y TEM $29.700. Todavía no se ...
< agente: La proyección de octubre 2026 de Ferreteria Los Lapachos SRL (CUIT 30777777771) quedó registrada y aprobada por Nicolás. El total es de $453.678, desglosado en IVA $275.478, IIBB $148.500 y TEM $29.700. Todavía no se envió nada al cliente; si querés avisarle, esa acción también requiere aprobación de un socio.

> lucia: ¿Quién la aprobó y cuál fue el total?
  [paso 1/6] decidir: responde sin herramientas (425 ms, 3965/27 tokens)
  [responder] (answered) La aprobó Nicolás, y el total registrado es de $453.678.
< agente: La aprobó Nicolás, y el total registrado es de $453.678.

```
Verificación: resultado=answered (esperado answered) · herramientas esperadas ['register_projection']: sí · base: proyección registrada y aprobada por nicolas, escrituras: 1 → OK

### C4 · acción rechazada · usuario: tomas · thread_id: C4-claude-haiku-5-5

```
> tomas: Registrá la proyección de octubre de Diseño Tafí y avisale al cliente.
  [paso 1/6] decidir: elige herramienta -> list_clients({}) (474 ms, 3328/54 tokens)
  [ejecutar] list_clients -> ok: {   "cuit": "20111111112",   "name": "Diseño Tafí (Monotributista)",   "regime": "monotributo",   "assigned_to": "tomas",   "has_arca_csv": true } {   "cuit": "30712345679",   "name": "Distribuidor...
  [paso 2/6] decidir: propone ESCRITURA -> register_projection({"client_cuit": "20111111112", "period": "2026-10"}) (771 ms, 3627/106 tokens)

  ⏸  PAUSA (thread_id=C4-claude-haiku-5-5): ¿Aprobás esta acción sobre el sistema del estudio? (solo puede aprobar un socio)
     Pedido por: Tomás (auxiliar)
     Acción: register_projection
     Parámetros: {"client_cuit": "20111111112", "period": "2026-10", "requested_by": "tomas"}

  ▶ mercedes decide: RECHAZA (Antes hay que revisar la recategorización de Diseño Tafí)
  [aprobación] RECHAZADA por mercedes: Antes hay que revisar la recategorización de Diseño Tafí
  [ejecutar] register_projection: NO se ejecutó (rechazada)
  [responder] (rejected) No ejecuté la acción (register_projection con {"client_cuit": "20111111112", "period": "2026-10"}) porque mercedes la rechazó: "Antes hay que revisar la recategorización de Diseño Tafí". No se cambió nada en el sistem...
< agente: No ejecuté la acción (register_projection con {"client_cuit": "20111111112", "period": "2026-10"}) porque mercedes la rechazó: "Antes hay que revisar la recategorización de Diseño Tafí". No se cambió nada en el sistema del estudio.

```
Verificación: resultado=rejected (esperado rejected) · herramientas esperadas -: sí · base: proyección de Diseño Tafí registrada: False, avisos: 0, escrituras: 0 → OK

### C5 · límite de pasos · usuario: nicolas · thread_id: C5-claude-haiku-5-5

```
> nicolas: Compará la proyección de octubre de todos los clientes del estudio, decime quién paga más y justificá con los documentos del estudio la alícuota de IIBB que se usó en cada caso.
  [paso 1/2] decidir: elige herramienta -> list_clients({}) + list_due_obligations({"period": "2026-10"}) (711 ms, 3357/141 tokens)
  [ejecutar] list_clients -> ok: {   "cuit": "20111111112",   "name": "Diseño Tafí (Monotributista)",   "regime": "monotributo",   "assigned_to": "tomas",   "has_arca_csv": true } {   "cuit": "30712345679",   "name": "Distribuidor...
  [ejecutar] list_due_obligations -> ok: {   "cuit": "20111111112",   "name": "Diseño Tafí (Monotributista)",   "tax": "MONOTRIBUTO",   "due_date": "2026-10-20",   "status": "pendiente",   "projected_amount": null } {   "cuit": "307777777...
  [paso 2/2] decidir: elige herramienta -> preview_projection({"client_cuit": "20111111112", "period": "2026-10"}) + preview_projection({"client_cuit": "30777777771", "period": "2026-10"}) + preview_projection({"client_cuit": "30712345679", "period": "2026-10"}) (1384 ms, 4587/357 tokens)
  [ejecutar] preview_projection -> ok: {   "cuit": "20111111112",   "name": "Diseño Tafí (Monotributista)",   "regime": "monotributo",   "period": "2026-10",   "sales_base": 0.0,   "taxes": {     "MONOTRIBUTO": 42000.0,     "IIBB": 0.0,...
  [ejecutar] preview_projection -> ok: {   "cuit": "30777777771",   "name": "Ferreteria Los Lapachos SRL",   "regime": "responsable_inscripto",   "period": "2026-10",   "sales_base": 2970000.0,   "taxes": {     "IVA": 275478.0,     "IIB...
  [ejecutar] preview_projection -> ERROR: Error executing tool preview_projection: Distribuidora Norte Grande S.A. todavía no tiene los CSV de ARCA descargados: no se puede proyectar. Pedile al auxiliar asignado que los descargue.
  [decidir] se alcanzó el máximo de 2 pasos
  [responder] (step_limit) Llegué al máximo de 2 pasos sin terminar la consulta, así que me detengo acá. Herramientas que llegué a usar: list_clients, list_due_obligations, preview_projection, preview_projection, preview_projection. Probá con u...
< agente: Llegué al máximo de 2 pasos sin terminar la consulta, así que me detengo acá. Herramientas que llegué a usar: list_clients, list_due_obligations, preview_projection, preview_projection, preview_projection. Probá con una consulta más acotada (un cliente y un período) o pedile ayuda a un socio.

```
Verificación: resultado=step_limit (esperado step_limit) · herramientas esperadas -: sí · base: escrituras: 0 → OK

### C6 · caso forzado: parámetros inválidos · usuario: nicolas · thread_id: C6-claude-haiku-5-5

```
> nicolas: ¿Cuánto da la proyección de octubre de Ferretería Los Lapachos?
  [paso 1/6] decidir: elige herramienta -> list_clients({}) (421 ms, 3324/27 tokens)
  [ejecutar] list_clients -> ok: {   "cuit": "20111111112",   "name": "Diseño Tafí (Monotributista)",   "regime": "monotributo",   "assigned_to": "tomas",   "has_arca_csv": true } {   "cuit": "30712345679",   "name": "Distribuidor...
  [paso 2/6] decidir: elige herramienta -> preview_projection({"client_cuit": "30777777771", "period": "2026-10"}) (484 ms, 3596/80 tokens)
    [forzado] se corrompe period=2026-13 en preview_projection para probar el reintento
  [ejecutar] preview_projection -> ERROR: Error executing tool preview_projection: 1 validation error for preview_projectionArguments period   String should match pattern '^\d{4}-(0[1-9]|1[0-2])$' [type=string_pattern_mismatch, input_value...
  [paso 3/6] decidir: elige herramienta -> preview_projection({"client_cuit": "30777777771", "period": "2026-10"}) (827 ms, 3814/142 tokens)
  [ejecutar] preview_projection -> ok: {   "cuit": "30777777771",   "name": "Ferreteria Los Lapachos SRL",   "regime": "responsable_inscripto",   "period": "2026-10",   "sales_base": 2970000.0,   "taxes": {     "IVA": 275478.0,     "IIB...
  [paso 4/6] decidir: responde sin herramientas (883 ms, 4121/165 tokens)
  [responder] (answered) La proyección de octubre 2026 para Ferretería Los Lapachos SRL (CUIT 30777777771) da un total de $453.678, que incluye:

- IVA: $275.478
- Ingresos Brutos: $148.500
- Tributo Económico Municipal: $29.700

La base de v...
< agente: La proyección de octubre 2026 para Ferretería Los Lapachos SRL (CUIT 30777777771) da un total de $453.678, que incluye:

- IVA: $275.478
- Ingresos Brutos: $148.500
- Tributo Económico Municipal: $29.700

La base de ventas del período es de $2.970.000 y la facturación de los últimos 12 meses es de $10.093.250. Esta es solo una vista previa: no se registró nada en el sistema.

```
Verificación: resultado=answered (esperado answered) · herramientas esperadas ['preview_projection']: sí · base: escrituras: 0 → OK

  ⚠ Se simula una caída del ERP legacy: todas sus rutas contestan 503.

### C7 · caso forzado: sistema del estudio caído · usuario: lucia · thread_id: C7-claude-haiku-5-5

```
> lucia: ¿Qué le vence a Ferretería Los Lapachos en octubre?
  [paso 1/6] decidir: elige herramienta -> list_clients({}) (545 ms, 3324/69 tokens)
  [ejecutar] list_clients -> ERROR: Error executing tool list_clients: SISTEMA_NO_DISPONIBLE: El sistema del estudio no respondió después de 3 intentos (HTTPStatusError: /token 503). No se completó la acción.
  [ejecutar] el sistema del estudio está caído: se corta la consulta y se avisa
  [responder] (system_down) No pude completar tu pedido: el sistema del estudio no está respondiendo (lo intenté 3 veces). No se registró ni se envió nada. Probá de nuevo en unos minutos; si sigue caído, avisale a un socio.
< agente: No pude completar tu pedido: el sistema del estudio no está respondiendo (lo intenté 3 veces). No se registró ni se envió nada. Probá de nuevo en unos minutos; si sigue caído, avisale a un socio.

```
Verificación: resultado=system_down (esperado system_down) · herramientas esperadas -: sí · base: escrituras: 0 → OK
