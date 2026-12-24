# Monitoreo del agente (Fases 17.1–17.4)

**Todo es local y opt-in donde sale algo de la máquina.** Solo metadatos; los cuerpos (prompts, resultados) no se registran sin `ANDROMEDA_DIAGNOSTICS=1`.

| Qué | Dónde | Estado |
|---|---|---|
| Panel «Salud del agente» (éxito por herramienta, motivos de parada, rondas p50/p95, compactaciones por ejecución, % de llamadas mal formadas) | Sistema → Salud del agente · `GET /api/session/health/summary` | Hecho. 6 idiomas. El incógnito no se guarda, así que no aparece |
| Exportación OTLP/HTTP con `gen_ai.*` | `ANDROMEDA_OTLP_ENDPOINT=http://127.0.0.1:4318` (por defecto apagado) | Hecho. Sin dependencias nuevas (JSON sobre HTTP). Sin contenido. Nunca en incógnito. Probado con receptor falso; **no probado contra un colector real** |
| Evals con modelo real | `scripts/eval_real.sh <modelo>` (lo lanzas tú) | Hecho el guion; **sin ejecutar** (necesita tu Ollama) |
| Contadores de coste (p95 de pasos, ms por herramienta) | Mismo panel | Parcial: no hay tiempo hasta el primer token medido en el servidor |

## Visores
No se empaqueta ninguno. Para ver los rastros: Langfuse (MIT, Docker) u otro colector OTLP apuntando a `127.0.0.1`. **No usar Phoenix** (Elastic License 2.0, no OSI).

## Convenciones
OpenTelemetry GenAI, estado «Development» (pueden cambiar). Se usan: `invoke_agent`, `execute_tool <nombre>`, `gen_ai.operation.name`, `gen_ai.agent.name`, `gen_ai.conversation.id`, `gen_ai.request.model`, `gen_ai.tool.name`, `gen_ai.response.finish_reasons`. **No se emiten** spans `chat <modelo>` ni tokens de entrada/salida/caché por llamada (el bucle no los registra todavía).

## Interruptor de emergencia (18.3)
`Ctrl/Cmd+Mayús+.` o la paleta («Detener todo»): cancela las tareas, cierra los conectores MCP (procesos hijos con sus credenciales) y deja una entrada en la cadena de auditoría. **No borra** secretos del llavero.

## Lectura de las pruebas reales que ya tienes (17.3) — qwen3:8b, `eval/results/tools-live-*.json`
Catálogo sintético; se juzga elección y argumentos de herramienta, no la respuesta final. Modos A, C y D tal como vienen en los JSON (no he reinterpretado su significado). Corrida de 3 repeticiones, 36 tareas:

| Modo | Éxito por intento (IC95) | pass^3 (necesarias) | Tokens medios/tarea | s medios | Intentos con llamada fallida |
|---|---|---|---|---|---|
| A | 88,9 % (81,6–93,5) | 93,3 % | 2 612 | 2,61 | 3 |
| C | 97,2 % (92,1–99,1) | 96,7 % | **855** | 2,15 | 3 |
| D | 96,3 % (90,9–98,6) | 93,3 % | 2 384 | 3,10 | **90** de 108 |

Lo que se puede decir: C gasta ~3× menos tokens que A y D, sin perder éxito (intervalos que se solapan con D; con n=30 el pass^3 no distingue modos). D tiene un 83 % de intentos con alguna llamada fallida pese a acertar al final: es el modo caro en reintentos. Lo que **no** se puede decir: que C sea mejor que D en éxito (intervalos solapados), ni que esto valga para otros modelos. Esto es **un modelo, un catálogo sintético, un día**.


## Autenticación de `/metrics` (3 dic)

`/metrics` exige el token de sesión del backend (`Authorization: Bearer <ANDROMEDA_SESSION_TOKEN>`).
- Compose: crea `deploy/monitoring/andromeda.token` (sin salto de línea) con ese valor; `prometheus.yml` lo lee con `credentials_file`. Define `GRAFANA_ADMIN_PASSWORD` antes de `docker compose up`.
- Kubernetes: `kubectl create secret generic andromeda-session -n andromeda --from-literal=token=$(openssl rand -hex 32)`; el Deployment lo inyecta como `ANDROMEDA_SESSION_TOKEN` y el ServiceMonitor lo usa como Bearer. La NetworkPolicy admite ingress desde el namespace `monitoring`.
- Alternativa sin token (solo red de confianza): `ANDROMEDA_METRICS_PUBLIC=1`.
- Los puertos de Prometheus, Grafana y MLflow del compose quedan ligados a `127.0.0.1`.
