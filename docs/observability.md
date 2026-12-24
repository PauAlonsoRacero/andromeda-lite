# Observabilidad (P41)

## /metrics (Prometheus, local)
Además de lo existente: `andromeda_tool_calls_total{tool}`, `andromeda_tool_errors_total{tool}`, `andromeda_tool_error_rate{tool}`,
`andromeda_goal_completion_rate` (ejecuciones terminadas / terminadas + fallidas), `andromeda_router_escalations_total`,
`andromeda_routing_override_total` (el usuario forzó otro modelo), `andromeda_memory_false_recall_total` (recuerdos inferidos
que el usuario borró), `andromeda_tool_selection_accuracy` (si se ejecutó el banco P12), y los de P44/P47/P49/P50.

## Trazas OTLP (opcional, apagado por defecto)
```
export ANDROMEDA_OTLP_ENDPOINT=http://127.0.0.1:6006      # Phoenix local
# export ANDROMEDA_OTLP_CONTENT=1                         # SOLO si quieres que viajen los textos de prompts/respuestas
```
Spans con nombres OTel GenAI (`invoke_agent`, `chat`, `execute_tool`, `retrieval`) y atributos `gen_ai.request.model`,
`gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.tool.name`. En incógnito no se envía nada; con «Sin red»
solo se admiten endpoints locales.

### Phoenix en local
```
docker run --rm -p 6006:6006 -p 4317:4317 arizephoenix/phoenix:<versión fijada>
```
Abre http://127.0.0.1:6006. (Docker es opcional; Phoenix también se instala con pip en un entorno aparte.)

## Promptfoo (opcional)
`eval/promptfoo/promptfooconfig.yaml`: proveedor HTTP contra `/api/chat` con el token de `runtime.json`; suites de calidad,
tool calling, seguridad (ASI01–ASI10) y routing con umbral de aprobados. Promptfoo no es dependencia del proyecto: se ejecuta
con `npx promptfoo@<versión fijada> eval -c eval/promptfoo/promptfooconfig.yaml`. Los umbrales de CI propios están en
`eval/runner` (P43), `eval/security/bench.py` (P17) y `scripts/release_gate.py` (P52).


## Autenticación de `/metrics` (3 dic)

`/metrics` exige el token de sesión del backend (`Authorization: Bearer <ANDROMEDA_SESSION_TOKEN>`).
- Compose: crea `deploy/monitoring/andromeda.token` (sin salto de línea) con ese valor; `prometheus.yml` lo lee con `credentials_file`. Define `GRAFANA_ADMIN_PASSWORD` antes de `docker compose up`.
- Kubernetes: `kubectl create secret generic andromeda-session -n andromeda --from-literal=token=$(openssl rand -hex 32)`; el Deployment lo inyecta como `ANDROMEDA_SESSION_TOKEN` y el ServiceMonitor lo usa como Bearer. La NetworkPolicy admite ingress desde el namespace `monitoring`.
- Alternativa sin token (solo red de confianza): `ANDROMEDA_METRICS_PUBLIC=1`.
- Los puertos de Prometheus, Grafana y MLflow del compose quedan ligados a `127.0.0.1`.
