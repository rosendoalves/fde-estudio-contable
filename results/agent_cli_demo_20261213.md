# Demo CLI PE4: pausa y retoma entre procesos (2026-12-13, claude-opus-5-5)

```
$ python src/studio_system.py seed --reset
Base lista: /home/user/fde-estudio-contable/data/studio_system.db

$ python src/mcp_client_demo.py
Servidor MCP 'estudio-contable': 6 herramientas

- list_clients [lectura] ()
    LECTURA. Lista los clientes del estudio: CUIT, razón social, régimen (monotributo o responsable_inscripto), auxiliar asignado y si ya tiene los CSV de ARCA descargados. Usala para encontrar el CUIT de un cliente cuando el usuario lo nombra por su nombre.
- get_client_status [lectura] (client_cuit: string, period: string)
    LECTURA. Estado de UN cliente en un período: sus vencimientos (impuesto, fecha, estado pendiente/proyectada/presentada, monto proyectado), la última proyección registrada y cuántos avisos se le enviaron. Usala para preguntas como "¿qué le vence a X?" o "¿ya se le avisó a X?".
- list_due_obligations [lectura] (period: string, status: pendiente|proyectada|presentada (opcional))
    LECTURA. Vencimientos de TODOS los clientes en un período, ordenados por fecha. Usala para preguntas generales como "¿qué vence en noviembre?" o "¿qué está pendiente de octubre?".
- preview_projection [lectura] (client_cuit: string, period: string)
    LECTURA. Calcula (sin guardar nada) la proyección de impuestos de un cliente para un período a partir de sus CSV de ARCA: base de ventas, IVA / IIBB / TEM o cuota de monotributo, total y facturación de los últimos 12 meses. Usala antes de registrar o para mostrar números al usuario.
- register_projection [ESCRITURA] (client_cuit: string, period: string, requested_by: string, approved_by: string)
    ESCRITURA (requiere aprobación de un socio). Registra en el sistema la proyección del período calculada desde los CSV de ARCA y pasa los vencimientos a estado 'proyectada' con su monto. No envía nada al cliente. requested_by = usuario que hace el pedido.
- send_projection_to_client [ESCRITURA] (client_cuit: string, period: string, message: string, requested_by: string, approved_by: string)
    ESCRITURA (requiere aprobación de un socio). Envía al cliente (bandeja de salida simulada) el aviso con la proyección YA REGISTRADA del período. Si no hay proyección registrada, falla: primero usá register_projection. requested_by = usuario que hace el pedido.

>>> call_tool('get_client_status', {'client_cuit': '30777777771', 'period': '2026-10'})
isError=False
{
  "client": {
    "cuit": "30777777771",
    "name": "Ferretería Los Lapachos SRL",
    "regime": "responsable_inscripto",
    "assigned_to": "lucia",
    "has_arca_csv": true
  },
  "period": "2026-10",
  "obligations": [
    {
      "tax": "TEM",
      "due_date": "2026-11-10",
      "status": "pendiente",
      "projected_amount": null
    },
    {
      "tax": "IIBB",
      "due_date": "2026-11-16",
      "status": "pendiente",
      "projected_amount": null
    },
    {
      "tax": "IVA",
      "due_date": "2026-11-18",
      "status": "pendiente",
      "projected_amount": null
    }
  ],
  "registered_projection": null,
  "notices_sent_to_client": 0
}

>>> call_tool('preview_projection', {'client_cuit': '30-77777777-1', 'period': '2026-13'})  # parámetros inválidos
[12/13/26 03:15:56] INFO     Tool 'preview_projection' rejected    server.py:450
                             arguments: ['client_cuit', 'period']               
isError=True
Error executing tool preview_projection: 2 validation errors for preview_projectionArguments
client_cuit
  String should match pattern '^\d{11}$' [type=string_pattern_mismatch, input_value='30-77777777-1', input_type=str]
    For further information visit https://errors.pydantic.dev/2.14/v/string_pattern_mismatch
period
  String should match pattern '^\d{4}-(0[1-9]|1[0-2])$' [type=string_pattern_mismatch, input_value='2026-13', input_type=str]
    For further information visit https://errors.pydantic.dev/2.14/v/string_pattern_mismatch

$ python src/agent.py ask --user lucia --thread demo-cli-1 "Registrá la proyección de octubre de Ferretería Los Lapachos"
> lucia: Registrá la proyección de octubre de Ferretería Los Lapachos
  [paso 1/6] decidir: elige herramienta -> list_clients({}) (976 ms, 3323/27 tokens)
  [ejecutar] list_clients -> ok: {   "cuit": "20111111112",   "name": "Diseño Tafí (monotributista)",   "regime": "monotributo",   "assigned_to": "tomas",   "has_arca_csv": true } {   "cuit": "30712345679",   "name": "Distribuidor...
  [paso 2/6] decidir: propone ESCRITURA -> register_projection({"client_cuit": "30777777771", "period": "2026-10"}) (1380 ms, 3591/79 tokens)

  ⏸  PAUSA (thread_id=demo-cli-1): ¿Aprobás esta acción sobre el sistema del estudio? (solo puede aprobar un socio)
     Pedido por: Lucía (auxiliar)
     Acción: register_projection
     Parámetros: {"client_cuit": "30777777771", "period": "2026-10", "requested_by": "lucia"}

  Para seguir: python src/agent.py resume --thread demo-cli-1 --approver <socio> --approve|--reject

[el proceso terminó; la conversación quedó pausada en data/agent_checkpoints.sqlite]

$ python src/agent.py state --thread demo-cli-1
{
  "thread_id": "demo-cli-1",
  "user": {
    "id": "lucia",
    "name": "Lucía (auxiliar)",
    "role": "auxiliar"
  },
  "steps": 2,
  "pending_approval": {
    "calls": [
      {
        "name": "register_projection",
        "args": {
          "client_cuit": "30777777771",
          "period": "2026-10"
        },
        "id": "toolu_01Ut5GsuX8H3g7Sh8vYU6nnN",
        "type": "tool_call"
      }
    ]
  },
  "outcome": "",
  "messages": 4,
  "next": [
    "request_approval"
  ]
}

$ python src/agent.py resume --thread demo-cli-1 --approver lucia --approve   # un auxiliar no puede aprobar
> retomando thread_id=demo-cli-1 con la decisión {'approved': True, 'approver': 'lucia', 'reason': ''}
  [aprobación] RECHAZADA por lucia: Lucía (auxiliar) no es socio y no puede aprobar
  [ejecutar] register_projection: NO se ejecutó (rechazada)
  [responder] (rejected) No ejecuté la acción (register_projection con {"client_cuit": "30777777771", "period": "2026-10"}) porque lucia la rechazó: "Lucía (auxiliar) no es socio y no puede aprobar". No se cambió nada en el sistema del estudio.

< agente: No ejecuté la acción (register_projection con {"client_cuit": "30777777771", "period": "2026-10"}) porque lucia la rechazó: "Lucía (auxiliar) no es socio y no puede aprobar". No se cambió nada en el sistema del estudio.
$ python src/agent.py ask --user lucia --thread demo-cli-2 "Registrá la proyección de octubre de Ferretería Los Lapachos"
> lucia: Registrá la proyección de octubre de Ferretería Los Lapachos
  [paso 1/6] decidir: elige herramienta -> list_clients({}) (1128 ms, 3323/27 tokens)
  [ejecutar] list_clients -> ok: {   "cuit": "20111111112",   "name": "Diseño Tafí (monotributista)",   "regime": "monotributo",   "assigned_to": "tomas",   "has_arca_csv": true } {   "cuit": "30712345679",   "name": "Distribuidor...
  [paso 2/6] decidir: propone ESCRITURA -> register_projection({"client_cuit": "30777777771", "period": "2026-10"}) (1025 ms, 3591/79 tokens)

  ⏸  PAUSA (thread_id=demo-cli-2): ¿Aprobás esta acción sobre el sistema del estudio? (solo puede aprobar un socio)
     Pedido por: Lucía (auxiliar)
     Acción: register_projection
     Parámetros: {"client_cuit": "30777777771", "period": "2026-10", "requested_by": "lucia"}

  Para seguir: python src/agent.py resume --thread demo-cli-2 --approver <socio> --approve|--reject

[proceso terminado; se retoma desde otro proceso con el mismo thread_id]

$ python src/agent.py resume --thread demo-cli-2 --approver nicolas --approve
> retomando thread_id=demo-cli-2 con la decisión {'approved': True, 'approver': 'nicolas', 'reason': ''}
  [aprobación] APROBADA por nicolas
  [ejecutar] register_projection -> ok: {   "projection_id": 1,   "status": "registrada",   "total_due": 453678.0,   "taxes": {     "IVA": 275478.0,     "IIBB": 148500.0,     "TEM": 29700.0   },   "approved_by": "nicolas" }
  [paso 3/6] decidir: responde sin herramientas (2262 ms, 3776/181 tokens)
  [responder] (answered) Listo: la proyección de octubre 2026 de Ferretería Los Lapachos SRL (CUIT 30777777771) quedó registrada. La aprobó Nicolás y tiene el ID 1.

- IVA: $275.478
- Ingresos Brutos: $148.500
- Tributo Económico Municipal: $...

< agente: Listo: la proyección de octubre 2026 de Ferretería Los Lapachos SRL (CUIT 30777777771) quedó registrada. La aprobó Nicolás y tiene el ID 1.

- IVA: $275.478
- Ingresos Brutos: $148.500
- Tributo Económico Municipal: $29.700
- **Total: $453.678**

Todavía no se le mandó nada al cliente. Si querés que se le avise, decime y preparo el envío, que también lo tiene que aprobar un socio.

$ python src/agent.py ask --user lucia --thread demo-cli-2 "¿Quién la aprobó y cuál fue el total?"
> lucia: ¿Quién la aprobó y cuál fue el total?
  [paso 1/6] decidir: responde sin herramientas (1062 ms, 3980/28 tokens)
  [responder] (answered) La aprobó Nicolás, y el total registrado es de **$453.678**.

< agente: La aprobó Nicolás, y el total registrado es de **$453.678**.

$ python src/agent.py ask --user tomas --thread demo-cli-3 "Registrá la proyección de octubre de Diseño Tafí y avisale al cliente"
> tomas: Registrá la proyección de octubre de Diseño Tafí y avisale al cliente
  [paso 1/6] decidir: elige herramienta -> list_clients({}) (1289 ms, 3327/27 tokens)
  [ejecutar] list_clients -> ok: {   "cuit": "20111111112",   "name": "Diseño Tafí (monotributista)",   "regime": "monotributo",   "assigned_to": "tomas",   "has_arca_csv": true } {   "cuit": "30712345679",   "name": "Distribuidor...
  [paso 2/6] decidir: propone ESCRITURA -> register_projection({"client_cuit": "20111111112", "period": "2026-10"}) (1710 ms, 3595/79 tokens)

  ⏸  PAUSA (thread_id=demo-cli-3): ¿Aprobás esta acción sobre el sistema del estudio? (solo puede aprobar un socio)
     Pedido por: Tomás (auxiliar)
     Acción: register_projection
     Parámetros: {"client_cuit": "20111111112", "period": "2026-10", "requested_by": "tomas"}

  Para seguir: python src/agent.py resume --thread demo-cli-3 --approver <socio> --approve|--reject

$ python src/agent.py resume --thread demo-cli-3 --approver mercedes --reject --reason "Faltan las NC"
> retomando thread_id=demo-cli-3 con la decisión {'approved': False, 'approver': 'mercedes', 'reason': 'Faltan las NC'}
  [aprobación] RECHAZADA por mercedes: Faltan las NC
  [ejecutar] register_projection: NO se ejecutó (rechazada)
  [responder] (rejected) No ejecuté la acción (register_projection con {"client_cuit": "20111111112", "period": "2026-10"}) porque mercedes la rechazó: "Faltan las NC". No se cambió nada en el sistema del estudio.

< agente: No ejecuté la acción (register_projection con {"client_cuit": "20111111112", "period": "2026-10"}) porque mercedes la rechazó: "Faltan las NC". No se cambió nada en el sistema del estudio.
```
