# ADR-008: Preguntas de servidores MCP al usuario (elicitation / MRTR): se mantiene A44 (NEW-04) [SUSTITUIDO por AND-104, 3 dic 2026]

## Estado
Estado: sustituido por AND-104 (3 dic 2026, ADR AND-104). Antes: propuesto (revisa Pau). Lote P7b. Mantiene el rechazo A44 con criterio explícito de reapertura.

## Contexto
- **A44** es el rechazo previo a que un servidor MCP pida datos al usuario en mitad de una operación. Hoy está en el código:
  `mcp/protocol.py` (`call_tool`) convierte `resultType: "input_required"` en error claro sin reintentar, y `_request`
  contesta `-32601` a cualquier petición del servidor al cliente (incluida la de preguntar). El cliente anuncia solo
  `{"tools": {}}` en `initialize` y `clientCapabilities: {}` en 2026-07-28. Lo documentan `docs/MCP-CONTRASTE-20260728.md`
  (fila MRTR) y lo fijan `tests/test_mcp_contrast_20260728.py` (`test_c_*`, `test_c2_*`, `test_roots_sampling_*`).
- El estudio `docs/estudio-comparativo-goose-P20.md` (mejora 4) y `docs/mcp-auditoria-P7.md` lo dejaron como pendiente.
- La especificación ofrece dos formas: la petición servidor→cliente de 2025-06-18/2025-11-25 (modo formulario con esquema
  plano y, desde 2025-11-25, modo URL para datos sensibles) y MRTR en 2026-07-28 (`input_required` + `inputRequests`, el
  cliente reintenta con `inputResponses`). **En este lote no se pudo releer la especificación en red**: la forma exacta de
  `inputRequests` no está verificada, y `docs/MCP-CONTRASTE-20260728.md` ya registra que escribir el cliente desde una
  descripción y no desde el texto oficial produjo dos errores reales (F49).
- Piezas reutilizables si se adopta: aprobaciones con espera (`agent/jobs.py`, `Job.approver`/`JobManager.approve`),
  tarjeta de permiso (`agent/permission_card.py`), cesión al humano (`browser/handoff.py`) y la autorización exacta de
  `routes/mcp.py::_authorize_user_call`.

## Opciones
1. **Mantener A44** (rechazo claro, sin reintento). Coste cero; ningún servidor puede inducir un formulario ni datos.
   Contra: un servidor que necesite confirmar (p. ej. coste antes de crear un recurso) falla en vez de preguntar.
2. **Adoptar solo confirmaciones** (sí/no con texto del servidor, sin campos libres). Menor superficie; aún requiere UI
   en el chat, cuota de rondas y comportamiento desatendido (programadas, Telegram).
3. **Adoptar formularios completos (MRTR + petición clásica)** sobre `Job.approver`: validación de esquema, tamaño,
   servidor, sesión y operación por ronda; aceptar/rechazar/cancelar; cuota de rondas y plazo total; datos de
   continuación como no confiables; contraseñas, tokens y pagos siempre por flujo externo (modo URL), nunca en el formulario.

## Decisión propuesta
**Opción 1 ahora**, con la opción 3 como diseño de referencia cuando se cumpla el criterio de reapertura. Motivos:
- el esquema de MRTR no está verificado contra el texto oficial y repetir el error F49 en una vía que pide datos al
  usuario es peor que no tenerla;
- Lite ejecuta muchas operaciones desatendidas (`core/schedules.py`, `core/telegram.py`, tareas de fondo): un formulario
  a mitad de llamada obliga a decidir qué pasa sin nadie delante; la única respuesta segura sería «rechazar», que es lo
  que ya ocurre;
- el texto de la pregunta lo controla el servidor: es superficie de phishing (pedir contraseñas, tokens o datos de pago
  con apariencia de diálogo nativo). Exige UI marcada como «pregunta del servidor X» y filtros que hoy no existen;
- no hay demanda medida: ninguna incidencia, test ni conector del repositorio depende de preguntar (no se ha medido en uso real).

## Consecuencias
- Un servidor que pida datos devuelve error comprensible; la operación **no continúa** y no se reintenta con datos
  inventados; responder nunca concede permisos de herramientas (no hay respuesta).
- Probado en `tests/test_new04_elicitation_rechazo.py`: petición en mitad de una llamada → `-32601`, ningún dato ni
  «aceptar», ninguna repetición de `tools/call`, sin capacidad anunciada.
- NEW-03 (tareas) no ofrece el estado `input_required` como interactivo: se muestra como estado, nada más.

## Qué medir para revisarla
- Número de servidores instalados por usuarios (catálogo/registro local, `mcp/catalog.py`) que fallan por `input_required`
  o por la petición rechazada (contarlo en el diagnóstico `mcp` antes de reabrir).
- Lectura verificada de la especificación vigente (`basic` + `client/elicitation` y MRTR) con su forma exacta.
- Reabrir si ≥ 2 conectores de uso real lo necesitan o si la especificación lo convierte en obligatorio; entonces
  implementar la opción 3 sobre `Job.approver`, con contraseñas y pagos solo por modo URL y cuota de rondas.
