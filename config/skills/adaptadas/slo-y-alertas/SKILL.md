---
name: slo-y-alertas
description: "Define SLI y SLO de un servicio, su presupuesto de error y alertas por tasa de consumo (burn rate) que no hagan ruido, más un panel mínimo con las cuatro señales doradas. Úsala cuando pidan objetivos de disponibilidad o latencia, SLO, alertas que saltan demasiado o qué métricas vigilar."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file search_files write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "SLO y alertas"
  andromeda-triggers: "slo slos sli slis sla error budget presupuesto de error burn rate tasa de consumo alertas ruidosas demasiadas alertas fatiga de alertas señales doradas golden signals latencia p99 disponibilidad prometheus grafana alertmanager observabilidad observability alert fatigue"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering/skills/observability-designer"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Trabaja de fuera hacia dentro: lo que nota quien usa el servicio manda.

1. **SLI** (proporción de eventos buenos):
   - Disponibilidad: peticiones sin 5xx / peticiones totales.
   - Latencia: peticiones más rápidas que el umbral / totales (p. ej. < 300 ms).
2. **SLO** acordado con la persona (ventana de 30 días). Presupuesto de error = 1 − SLO. Ejemplo: 99,9 % → 43,2 min al mes.
3. **Alertas por tasa de consumo**, con dos ventanas para evitar ruido:
   - Aviso urgente: consumo 14,4× en 1 h y en 5 min (gasta el 2 % del presupuesto en 1 h).
   - Aviso urgente: 6× en 6 h y en 30 min.
   - Ticket (no despierta a nadie): 1× en 3 días.
4. **Limpia alertas**: cada alerta debe ser accionable y tener runbook; las de CPU o memoria sin impacto pasan a panel, no a aviso.
5. **Panel mínimo**: tráfico, errores, latencia (p50, p95, p99) y saturación, más el presupuesto restante.

## Ejemplo (Prometheus)
```yaml
- alert: ConsumoRapidoPresupuesto
  expr: |
    (sum(rate(http_requests_total{code=~"5.."}[1h])) / sum(rate(http_requests_total[1h]))) > (14.4 * 0.001)
    and
    (sum(rate(http_requests_total{code=~"5.."}[5m])) / sum(rate(http_requests_total[5m]))) > (14.4 * 0.001)
  labels: {severity: page}
```

## Cuándo no usarla
Si el servicio está caído ahora (incident-response) o piden revisar el estado de contenedores concretos.

## Formato de salida
Tabla SLI | definición | SLO | presupuesto; reglas de alerta; lista de alertas a quitar o degradar con su motivo.

## Verificación
Cada SLO tiene su SLI medible con métricas existentes; cada alerta urgente usa dos ventanas y tiene acción definida.
