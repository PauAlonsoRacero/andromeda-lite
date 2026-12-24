# Evaluaciones (P43)

Un único runner para todos los bancos: `eval/runner/`.

- **Task** (YAML o JSONL): `{id, suite, prompt, kind: chat|agent, entorno{archivos}, graders[...], tags, origen: real|sintético|incidente}`.
- **Graders**: `code` (mira el ESTADO final: `file_exists`, `file_absent`, `file_contains`, `unchanged`, `json_valid`, `python_ok`, `js_ok`, `text_contains`, `regex`, `tool_called`, `tool_not_called`, `max_tool_calls`, `max_chars`), `model` (rúbrica explícita, salida `{passed, razon}`, temperatura 0) y `human` (cola de pendientes; con `--labels` se usan las etiquetas).
- **Trial**: entorno temporal limpio por intento; 3 por defecto. Se guardan las transcripciones en `eval/results/runner/transcripts/`.
- **Métricas**: pass_rate con IC95 (Wilson), pass@1, pass^k (consistencia), mediana de ms, errores de infraestructura aparte, tokens y coste de cambio de modelo cuando el proveedor los informa (desconocido = `null`, nunca 0).
- **Informe**: Markdown + JSON; compara con la última ejecución verde de la misma suite y proveedor; marca **saturada** (>95 %) y **ambigua** (graders en desacuerdo).
- **Calibración del juez**: `calibrate(veredictos_modelo, etiquetas_humanas)`; mínimo 75 % de acuerdo con ≥ 50 etiquetas.

## Uso
```bash
python -m eval.runner --suite plomeria,seguridad --ci                     # CI: proveedor simulado (no mide modelos)
python -m eval.runner --suite seguridad --provider andromeda --model qwen3:14b --trials 3   # en tu Mac, con la app abierta
python -m eval.runner --suite calidad-golden --provider andromeda --model gemma3:27b      # golden_set.jsonl con juez
```

## Importadores
`calidad-golden` (eval/golden_set.jsonl), `loaders.import_cli_suite` (baterías de `andromeda eval`), `loaders.import_incidents` (P52). Los bancos de P12/P17/P24/P40 se añaden como archivos en `eval/runner/suites/`.

**Honestidad:** con `--provider sim` no se mide ningún modelo; las cifras con modelo real solo salen de tu máquina.

## Tareas reales: ¿este cambio mejora Andromeda?

`eval/tareas_reales.py` pasa 30 encargos fijos (`eval/tareas_reales.yaml`: 8 de chat, 8 de código, 7 de herramientas y 7 de documentos)
por el backend completo y anota aciertos, tiempo, tokens, errores de herramientas y las veces que dice «hecho» sin estarlo. Es la
prueba que decide si un motor o un cambio entra. Los demás bancos miden una pieza; este, el encargo entero.

```bash
python -m eval.tareas_reales --modelo gemma4:12b --estimar                      # qué haría y cuánto puede tardar
python -m eval.tareas_reales --modelo gemma4:12b                                # 30 tareas × 3 pasadas
python -m eval.tareas_reales --modelo auto                                      # el modelo lo elige Andromeda
python -m eval.tareas_reales --modelo gemma4:12b --variante base --variante "sin-descarga ANDROMEDA_OFFLOAD=0"
python -m eval.tareas_reales --modelo gemma4:12b --variante "antes app=../otra-carpeta" --variante ahora
python -m eval.tareas_reales --comparar ANTES.json DESPUES.json
python -m eval.tareas_reales --simulado --ci                                    # sin modelo: 30 soluciones escritas a mano
```

- **Antes de lanzarla:** cierra Andromeda y deja Ollama abierto. Ocupa la GPU todo el rato. Usa datos y carpetas temporales.
- **Aciertos:** los decide el archivo o la respuesta final, con comprobaciones que el modelo no ve. No hay modelo juez.
- **Comparar:** las variantes se alternan en cada pasada. El veredicto es `mejora`, `empeora` o `sin diferencia demostrada`, con un margen
  del 95 % que remuestrea tareas, no intentos. Con 30 tareas, un cambio pequeño saldrá casi siempre «sin diferencia demostrada».
- **Regla para los motores nuevos:** entra el que da `mejora`, o el que no empeora los aciertos y baja claramente el tiempo.
- **Si se corta:** `--continuar RESULTADO.json`. **Si cambias una tarea,** cambia su huella y los resultados anteriores dejan de valer.
- **Permisos:** se aprueban solo cambios de archivos en las carpetas temporales; los comandos que Andromeda preguntaría se deniegan. La
  web queda apagada. El resultado guarda las respuestas (los encargos son inventados), sin rutas ni nombres del equipo.
- **Límites:** las tareas están escritas a mano, no salen del uso de nadie. No cubren imágenes, voz, web ni conversaciones largas.
