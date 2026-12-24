# MOD-03 · MOD-04 — rendimiento de inferencia medido y estados del modelo

## MOD-03 · Rendimiento de inferencia medido
- `eval/inference_bench.py`: modelo × contexto × longitud de prompt; mide primer token, tokens/s (generación y lectura del prompt), carga y
  memoria que reporta Ollama. Temperatura 0, semilla fija, mediana de las repeticiones junto con los ensayos, fecha y hardware.
  Un resultado vale solo para ese modelo y ese equipo. No toca el Ollama de la persona (`--spawn --consent-spawn` lanza uno propio en otro puerto).
- `config/inference_measured.json` + `backend/app/core/inference_evidence.py`: cada valor por defecto de la inferencia declara su evidencia
  (`measured` con archivo de resultado real, modelo y hw_id, o `hypothesis`). Hoy **todos son hipótesis** (no había Ollama con modelos reales
  aquí); hay un techo `max_hypotheses` que solo puede bajar. `safe_configs` solo devuelve lo medido para ese modelo y equipo.
- Las variables del servidor de Ollama solo se aplican si la app lanza Ollama o hay consentimiento. No se actualiza Ollama ni se usa `iogpu.wired_limit_mb`.
- Calibración de la SELECCIÓN de modelo por nivel de potencia con las mediciones reales del repo: `scripts/mod03_calibrar.py` (ver `docs/dev/mod03-calibracion.md`: qué se derivó de datos y qué sigue siendo hipótesis).
- Pruebas: `tests/test_v10_mod03_rendimiento.py` (servidor falso; los resultados simulados se guardan como `inference-sim-*` y no valen como medición).

## MOD-04 · Estados claros del modelo y del proveedor
- `backend/app/inference/model_state.py`: un solo contrato `absent · loading · ready · degraded · error` con `cause` (código estable), `action`
  (código de acción sugerida) y, si el modelo se cambió solo, `switch {from,to,reason}`. Nunca devuelve texto crudo del proveedor.
- `GET /api/inference/state?model=&loading=` (en `routes/inference_health.py`) aporta los datos de `/api/ps`, lo instalado y el último cambio.
- Interfaz: `components/ModelStatus.jsx` + `services/modelState.js` (usados por `Chat.jsx`, `SysIndicator.jsx`, `InferenceHealth.jsx`); claves `modelstate.*` en 6 idiomas.
- Pruebas: `tests/test_v10_mod04_estados.py`, `frontend/test/modelstate_mod04.test.mjs`. QA-10 R1 prueba la caída y vuelta real del proveedor.
