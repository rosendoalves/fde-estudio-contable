# Demo de integración PE5 · modelo claude-opus-5-5 · 20261213_034848
```
ERP legacy en http://127.0.0.1:41023 · WhatsApp de prueba en http://127.0.0.1:41873

## 1. OAuth2 client credentials y scopes mínimos

POST /token scope=lectura -> HTTP 200 scope=lectura expires_in=900 s
  claims del JWT: {'iss': 'legacy-erp-auth', 'aud': 'legacy-erp-api', 'sub': 'studio-agent', 'scope': 'lectura'}
GET /api/v1/customers con token de lectura -> HTTP 200 {"RC":"00","MSG":"OK","DATA":[{"CM_ID":1,"CM_TAXID":"30-77777777-1","CM_NAME":"  FERRETERIA LOS LAPACHOS SRL ","CM_COND":"RI","CM_ASSIGNED":"LUCIA","CM_CSVPATH":"data/sample/client_ri","CM_UPDATED":"15/10/2026"},{"CM_ID":2,"CM_TAXID":"20111111112","CM_NAME"...
POST /api/v1/projections con token de LECTURA -> HTTP 403 WWW-Authenticate: Bearer error="insufficient_scope", error_description="hace falta el scope escritura", scope="escritura"
POST /token del agente pidiendo scope presentacion -> HTTP 400 {"detail":{"error":"invalid_scope","error_description":"studio-agent no puede pedir: presentacion"}}
GET con token inválido -> HTTP 401 {"detail":{"error":"invalid_token","error_description":"token inválido: DecodeError"}}

## 2. Adaptador: datos sucios del legacy -> modelos limpios

crudo  : {"DS_ID": 1, "DS_TAXID": "30-77777777-1", "DS_TAX": "I.V.A.", "DS_PERIOD": "10/2026", "DS_DUEDATE": "18/11/2026", "DS_STATUS": "P", "DS_AMOUNT": null}
limpio : {"id":1,"cuit":"30777777771","tax":"IVA","period":"2026-10","due_date":"2026-11-18","status":"pendiente","projected_amount":null}
crudo  : {"DS_ID": 2, "DS_TAXID": "30-77777777-1", "DS_TAX": "IIBB", "DS_PERIOD": "202610", "DS_DUEDATE": "20261116", "DS_STATUS": "PEND", "DS_AMOUNT": ""}
limpio : {"id":2,"cuit":"30777777771","tax":"IIBB","period":"2026-10","due_date":"2026-11-16","status":"pendiente","projected_amount":null}
crudo  : {"DS_ID": 3, "DS_TAXID": "30-77777777-1", "DS_TAX": "TEM", "DS_PERIOD": "10/2026", "DS_DUEDATE": "2026-11-10", "DS_STATUS": "pendiente", "DS_AMOUNT": "NULL"}
limpio : {"id":3,"cuit":"30777777771","tax":"TEM","period":"2026-10","due_date":"2026-11-10","status":"pendiente","projected_amount":null}
crudo  : {"DS_ID": 4, "DS_TAXID": "30-77777777-1", "DS_TAX": "I.V.A.", "DS_PERIOD": "202611", "DS_DUEDATE": "18/12/2026", "DS_STATUS": " Pendiente", "DS_AMOUNT": "-"}
limpio : {"id":4,"cuit":"30777777771","tax":"IVA","period":"2026-11","due_date":"2026-12-18","status":"pendiente","projected_amount":null}
crudo  : {"CM_ID": 1, "CM_TAXID": "30-77777777-1", "CM_NAME": "  FERRETERIA LOS LAPACHOS SRL ", "CM_COND": "RI", "CM_ASSIGNED": "LUCIA", "CM_CSVPATH": "data/sample/client_ri", "CM_UPDATED": "15/10/2026"}
limpio : {"cuit":"30777777771","name":"Ferreteria Los Lapachos SRL","regime":"responsable_inscripto","assigned_to":"lucia","sample_dir":"data/sample/client_ri","updated_on":"2026-10-15"}
filas: 19 crudas, 18 limpias, 1 descartada(s): [('SELLOS', '31/02/2026')]

## 3. Servidor MCP de la PE4 sobre el legacy (mismo contrato)

- list_clients()
- get_client_status(client_cuit, period)
- list_due_obligations(period, status)
- preview_projection(client_cuit, period)
- register_projection(client_cuit, period, requested_by, approved_by)
- send_projection_to_client(client_cuit, period, message, requested_by, approved_by)
call_tool get_client_status -> ok=True
{
  "client": {
    "cuit": "30777777771",
    "name": "Ferreteria Los Lapachos SRL",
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

## 4. Webhook seguro con cola (formato WhatsApp Business)

firma HMAC inválida -> HTTP 401 {"detail":"firma HMAC inválida"}
evento de hace 6 minutos -> HTTP 401 {"detail":"evento vencido (más de 5 minutos)"}

entrante (WhatsApp Business): {"from": "5493810000003", "id": "wamid.HBgNNTQ5MzgxMDAwMDAwMxUCABIYFDNBQjQ1", "timestamp": "1797133734", "type": "text", "text": {"body": "Hola, ¿qué le vence a Ferretería Los Lapachos en octubre?"}}
evento válido -> HTTP 200 en 4 ms: {'status': 'accepted', 'queued': ['wamid.HBgNNTQ5MzgxMDAwMDAwMxUCABIYFDNBQjQ1'], 'duplicates': [], 'elapsed_ms': 1.6}
mismo event_id otra vez -> HTTP 200 en 2 ms: {'status': 'accepted', 'queued': [], 'duplicates': ['wamid.HBgNNTQ5MzgxMDAwMDAwMxUCABIYFDNBQjQ1'], 'elapsed_ms': 0.4}
segundo mensaje (pide una escritura) -> HTTP 200 en 3 ms: {'status': 'accepted', 'queued': ['wamid.HBgNNTQ5MzgxMDAwMDAwMxUCABIYFDNBQjQ2'], 'duplicates': [], 'elapsed_ms': 1.1}

... el trabajador procesa la cola en segundo plano (agente real) ...

## 5. Canal: estado de los eventos y respuestas enviadas al servidor de prueba

evento ABIYFDNBQjQ1 de 5493810000003: status=done intentos=1 (agente 5.4 s)
evento ABIYFDNBQjQ2 de 5493810000003: status=done intentos=1 (agente 0.8 s)
POST /v21.0/100000000000001/messages -> to=5493810000003 id=wamid.MOCK4D6AEF12FF32428F
  "¡Hola Lucía! Estos son los vencimientos de Ferretería Los Lapachos SRL (CUIT 30777777771) para el período 2026-10:

- *TEM:* vence el 10/11/2026, pendiente.
- *IIBB:* vence el 16/11/2026, pendiente.
- *IVA:* vence el 18/11/2026, pendiente.

Todavía no hay una proyección registrada, así que no hay montos cargados ni se le mandó ningún aviso al cliente. Ya están descargados los archivos de ARCA. Si querés, puedo calcular la proyección para ver los números antes de registrarla."
POST /v21.0/100000000000001/messages -> to=5493810000003 id=wamid.MOCK49EFBEF373D24438
  "Tu pedido (register_projection) quedó pendiente de aprobación de un socio. Te aviso por acá cuando se resuelva. Referencia: wa-5493810000003."
escrituras en el ERP mientras la proyección espera la aprobación de un socio: 0

## 6. Sistema caído: reintentos con tope

  GET /api/v1/customers intento 1/3: HTTPStatusError: /token 503
  GET /api/v1/customers intento 2/3: HTTPStatusError: /token 503
  GET /api/v1/customers intento 3/3: HTTPStatusError: /token 503
LegacyUnavailable tras 1.5 s: El sistema del estudio no respondió después de 3 intentos (HTTPStatusError: /token 503).
(la respuesta del agente ante la caída está en la conversación C7 de run_conversations.py)
```
