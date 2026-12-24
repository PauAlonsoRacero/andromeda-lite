# Pruebas con modelos reales (Fase 13) — qué ejecutar y qué enviar

Requisitos: Ollama arrancado y el modelo instalado (`ollama pull qwen3:8b`). Desde la carpeta del proyecto, con el entorno de Python del backend.
Cada prueba escribe un JSON en `eval/results/`; ese archivo es lo que hay que enviar. Ninguna toca tus datos ni usa la red.

## 1. Comparar los modos de herramientas (≈ 1 h con un 8B)
    python eval/tools/ondemand.py --mode ollama --model qwen3:8b
Prueba A (todos los esquemas), B (selector anterior), C (selector unificado) y D (carga diferida) con 36 tareas × 3 repeticiones.
Rápida (≈ 10 min): `--reps 1 --limit 12 --modes A,C,D`. Repite con otro tamaño de modelo (4B y 14B o más) si puedes.
Decide la puerta de la Fase 13: un modo nuevo solo pasa a ser el predeterminado si gana en éxito sin empeorar `pass^3`.

## 2. Caché KV de Ollama (≈ 5 min)
    python eval/tools/kvcache.py --model qwen3:8b
Compara cuánto prompt reutiliza Ollama entre dos peticiones seguidas en cuatro situaciones (ver la cabecera del script).
Lo que importa: `diferida_nuevo` debe reutilizar bastante más que `diferida_viejo`, y `select_cambia` muestra el coste actual del modo `select`.
Si `reutilizado` sale `None`, tu versión de Ollama no informa `prompt_eval_count` con caché: dímelo y miro otra señal.

## 3. Curva para recalibrar `tool_budget` (≈ 20 min por modelo)
    python eval/tools/ondemand.py --mode ollama --model qwen3:8b --modes A --sweep 4,8,16,31 --reps 3
    python eval/tools/calibrate.py eval/results/tools-live-qwen3_8b-*.json
Propone `max_tools` y `max_tokens`; no modifica el código. Cambia un umbral solo con la misma tendencia en más de un modelo del mismo tamaño.

## 4. Mac (WKWebView)
Sigue `docs/PRUEBA-MACOS.md` y ejecuta `scripts/macos_smoke.sh`; envía la salida completa y capturas de lo que falle.

## Límites
Catálogo sintético; se juzga la elección de herramienta y sus argumentos, no la respuesta final; muestras pequeñas (intervalos anchos).

## 5. Repetir con la Ollama ACTUAL (Fase 16.2, 30-oct-2026) — lo ejecutas tú en tu Mac
Los bancos de la Fase 13 se midieron con **Ollama 0.13.3**. La última versión que se vio es la **0.40.13** (29-oct-2026, leída en un agregador de notas, **no** en GitHub: comprueba la tuya con `ollama --version`). **No cambies umbrales con los datos viejos.**

Antes de medir, anota en el informe:
1. `ollama --version` y `curl -s localhost:11434/api/version`.
2. Memoria unificada del Mac (Información del Sistema).
3. Con el modelo cargado, `ollama ps`: columna **PROCESSOR** (debe decir 100 % GPU) — es lo único que prueba que el modelo va en GPU; la app no puede ver si es MLX o Metal.
4. Si usas `OLLAMA_FLASH_ATTENTION`, `OLLAMA_KV_CACHE_TYPE`, `OLLAMA_CONTEXT_LENGTH`, `OLLAMA_NUM_PARALLEL`: cuáles y con qué valor.

Luego repite los apartados 1, 2 y 3 con el mismo modelo, y compara con `eval/results/` de la Fase 13:
- `tool_budget`: ¿la curva cambia de forma? Solo se recalibra si cambia el punto de quiebre, no por una diferencia de unos puntos.
- Modo por defecto (`select`) y reordenación del prompt diferido: ¿sigue ganando?
- Caché KV: ¿el prefijo estable se reutiliza más? (`kvcache.py` imprime los tiempos de la 2.ª petición.)
- **Mide `num_ctx` fijo frente al valor por defecto:** un contexto distinto entre llamadas recarga el modelo y pierde la caché.
- Tasa de llamadas mal formadas por modelo: ahora queda en el evento `done` (`calls`, `malformed`); más de 1 de cada 20 es un problema.

Envía los JSON de `eval/results/` y el texto del punto 3. Puerta: ningún valor cambia sin dos ejecuciones que coincidan.
