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
