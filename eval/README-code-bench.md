# Banco de Code (HAR-A11)

Tareas de Andromeda Code (crear página, corregir fallo, refactor) en `eval/code_bench_tasks.json`, ejecutadas con el bucle
de producción (`AgentLoop` + `build_registry(patch=True)`) sobre una carpeta temporal. Mide por tarea rondas, llamadas,
errores de herramienta, segundos, tokens (si Ollama los da) y éxito. **El éxito lo decide el estado final de los archivos**
(`checks`), no lo que diga el agente.

```bash
python -m eval.code_bench --ci                                   # simulado (oráculo); puerta de CI, no mide ningún modelo
python -m eval.code_bench --ollama --model qwen3:8b --reps 3     # Ollama real (OLLAMA_HOST o 127.0.0.1:11434)
python -m eval.code_bench --ollama --model qwen3:8b --tool-mode structured --solo corregir_suma
```

Con `--ollama` escribe `eval/results/code-bench-<modelo>-<commit>-<fecha>.json` y `.md` (el directorio sigue ignorado por git).
Dos resultados son comparables solo si coinciden `tareas_sha` (versión del banco) y `tool_mode`; `sha` es el commit del repo.
Las cifras de tasa de fallo de `edit_file`/`apply_patch` (HAR-A02) y de JSON roto (HAR-A10) salen de `errores_herramienta`
con modelo real; el modo simulado solo prueba el arnés (incluye a propósito un `edit_file` ambiguo en `corregir_suma`).
Test: `tests/test_har_a11_banco_code.py`.
