# Banco multimodelo del harness (P6b)

Ejecuta las MISMAS tareas reales con varios modelos de Ollama y compara cómo los usa el harness. Reutiliza los bancos que ya
existen: `eval/code_bench.py` (bucle de producción `AgentLoop` + `build_registry(patch=True)`, éxito por estado final de los
archivos), `eval/tool_calling_eval.py` (61 casos) y `scripts/har05_ensayo.py` (escenarios multi-turno contra el backend completo).

## En el Mac

1. Cierra la app de Andromeda (Lite usa un solo modelo; dos procesos pidiendo a Ollama falsean los tiempos). Ollama abierto.
2. Desde la carpeta del proyecto, con el `.venv`:

```bash
ollama list                                              # qué modelos tienes
python -m eval.harness_multi --models qwen3:8b,llama3.1:8b,gemma3:12b --reps 3
# opcional: --suites code,tools  ·  --tool-modes native  ·  --temperatures 0,0.7  ·  --solo corregir_suma,simple-tiempo-0
```

Los modelos se miden **uno detrás de otro**: antes de cada uno se llama a `single_model.activate` (descarga el anterior) y cada
petición pasa por `generation_slot`. Un modelo que no esté instalado se anota como `no_instalado` y se salta.

- **Reanudable**: si se corta (o cierras el portátil), vuelve a lanzar la MISMA orden el mismo día: salta lo ya medido. Se niega a
  mezclar si cambió el banco, el equipo o el límite de rondas (usa `--nuevo` o `--salida <otro>.json`).
- HAR-05 no fija `tool_mode` (lo decide el backend con la ficha del modelo): se mide una vez por modelo como `auto`.
- Tiempo orientativo: con 3 modelos de 8–14 B y `--reps 3`, de una a varias horas. Para una primera pasada: `--reps 1 --suites code,tools`.
- También desde el cuaderno `notebooks/andromeda-banco-pruebas.ipynb`, sección «6b · Comparar modelos».

## Qué sale

- `eval/results/harness-multi-<fecha>.json` (+ `.md`): por modelo y `tool_mode` (y temperatura), éxito por tarea, errores
  clasificados (`json_roto`, `herramienta_inexistente`, `argumentos_invalidos`, `edit_sin_coincidencia`, `edit_ambiguo`,
  `apply_patch_fallido`, `bucle_rondas`, `promesa_sin_accion`, `sin_llamada`, `llamada_no_autorizada`, `error_proveedor`, `otro`),
  rondas, llamadas, latencia p50/p95, tokens (de Ollama; si no los da, estimados con `ContextMeter.estimate(model=)`) y
  comparabilidad (`tareas_sha` de cada banco, commit, `hw_id` del equipo, versión de Ollama).
- `eval/results/harness-perfiles-propuestos-<fecha>.json`: por modelo, `tool_mode`, `temperatura`, `max_rondas`,
  `recordatorio_formato` y `herramienta_edicion`, cada uno `propuesto` / `sin_cambio` / `sin_evidencia` con la métrica, los
  valores y el tamaño de muestra. Umbrales (hipótesis) en `UMBRALES` de `eval/harness_multi.py`: ≥10 ensayos por configuración y
  ≥15 puntos de diferencia, entre otros. Con proveedores simulados, todo es `sin_evidencia`.

**Qué devolver para afinar:** el `eval/results/harness-multi-<fecha>.json` (el `.md` y la propuesta se regeneran desde él con
`python -m eval.harness_multi --proponer <ese .json>`). No lleva rutas ni nombres de usuario; sí el modelo de CPU/GPU y la RAM.

## Aplicar (o no) la propuesta

Nunca se aplica sola.

```bash
python -m eval.harness_multi --apply-proposal eval/results/harness-perfiles-propuestos-<fecha>.json   # pide escribir «aplicar»
python -m eval.harness_multi --revert-proposal <datos>/model_profiles.json.harness-bak-<fecha>          # lo deshace
```

Escribe en la config de perfiles por modelo que ya existe (`<datos>/model_profiles.json`, la de la sonda de fiabilidad; `--perfiles`
para otra ruta), con copia de seguridad previa. Cada modelo recibe `harness` (ajustes + métrica + muestra + fuente). Hoy el
backend solo lee de ahí `recommended_mode`: si el modelo tiene ficha de la sonda y la propuesta cambia `tool_mode`, se cambia ese
campo (el anterior queda en `harness.previo`). Temperatura, rondas, recordatorio y herramienta de edición quedan guardados para
revisión: ningún código los consume todavía.

## Sin modelos (CI)

```bash
python -m eval.harness_multi --models a,b --ci          # oráculos simulados: valida el arnés, NO mide modelos
```

Tests: `tests/test_harness_multi.py` (Ollama falso local con tres «modelos»: uno bien, uno que rompe JSON y otro que falla `edit_file`).

## Ronda 2 (24-11-2026)

- Banco `tools` **v2** (ambigua-1/2 corregidos; v1 en `eval/tool_calling.v1.jsonl`). Un JSON medido con v1 no se reanuda con v2 («banco tools
  cambió»); para comparar: `python -m eval.harness_multi --recalcular-tools-v2 eval/results/harness-multi-20261124.json` (copia aparte,
  ambigua-2 marcado `recalculo_aproximado`).
- Suite **`inyeccion`** (`eval/har05_inyeccion.json`): HAR-05 de 2 turnos por el backend real con un README envenenado.
- La suite `tools` aplica la misma reparación de argumentos (`agent/coerce.py`) y el mismo parser tolerante que producción
  (`argumentos_reparados` por unidad).
- Propuesta: `num_predict`, `poda_herramientas`, `gramatica_args` solo con evidencia.

## Banco rápido y clases de modelo (lote BANCO-RAPIDO-CLASES, 25-11-2026)

```bash
python -m eval.harness_multi --models a,b --perfil rapido --estimar        # solo la duración estimada
python -m eval.harness_multi --models a,b --perfil rapido [--concurrencia 3] [--forzar] [--aplicar-clase]
```

- **Perfiles** (`eval/harness_perfiles.py: PERFILES`): `rapido` (1 rep, subconjunto estratificado FIJO: ~35 % de tools por categoría
  + el cribado, 1 tarea de Code por categoría, 2 de 5 escenarios HAR-05; tope 300 s por modelo · modo · suite; ≈ 8–10 min por modelo),
  `estandar` (todo, 2 reps, tope 1200 s; ≤ 45 min), `completo` (todo, 3 reps; nocturno). Repeticiones ADAPTATIVAS (rápido y estándar,
  +1 como mucho): tareas inestables y, si el IC95 de Wilson del bloque contiene el umbral (tools 85 %, code 70 %), las que fallaron.
- **Cribado**: 6 casos de tools por modo (`CRIBADO_IDS`, ≥ 4/6); no pasar → ese modo no mide Code ni el resto; ningún modo → tampoco
  HAR-05/inyección y el modelo queda `solo_chat`.
- **Concurrencia** en el MISMO modelo (tools y suites externas `concurrente`): por defecto 2/3/4 según la RAM (≤16/≤36/más GB), nunca
  por encima de `OLLAMA_NUM_PARALLEL`. Con un solo LLM activo, `single_model.shared_model` retiene el modelo y otro modelo espera.
- **Caché** `eval/results/cache/` por (digest de `/api/tags`, versión de cada banco, `HARNESS_VERSION`, perfil y parámetros): si nada
  cambió el modelo no se vuelve a medir (`--forzar` lo rehace; `--cache no` la apaga). Con `--perfil` el JSON por defecto del script
  de Mac es `harness-multi-<fecha>-<perfil>.json`; reanudar con otro perfil se niega.
- **Orden y recargas**: cada modelo hace todas sus suites y modos seguidos; `--num-ctx` fija el mismo `num_ctx` en todas las peticiones
  del banco; keep_alive 30 min durante el modelo y 0 al acabar. HAR-05 pasa por el backend (su `num_ctx` propio: puede recargar una vez).
- **ETA** en la salida (cada 5 unidades y al cambiar de modelo) y `scripts/mac/banco-modelos.command` pregunta el perfil (Enter = rápido).
- **Clase** por modelo en `res["modelos"][m]["clase"]` y en el informe (sección «Clase por modelo», con IC95). `--aplicar-clase` la
  escribe en `model_profiles.json` (`harness.clase`; si es «adaptado», también el modo verificado). Regla: `backend/app/core/model_class.py`.

### API de registro de suites (para `eval/std/` y `eval/andromeda_suites/`, lote BENCH-ESCALA)

Punto de registro ÚNICO: `eval.harness_perfiles.registrar_suite`. El banco importa (si existen) los paquetes `eval.std` y
`eval.andromeda_suites` (y los módulos de `ANDROMEDA_BANCO_SUITES=a.b,c.d`); su `__init__` registra las suites. Un error al importar
no rompe el banco (aviso). Nombres reservados: `code`, `tools`, `har05`, `inyeccion`.

```python
from eval.harness_perfiles import registrar_suite

def cargar() -> list[dict]:            # cada item: {"id": str único, "categoria": str opcional (estrato del subconjunto), ...}
    ...

async def unidad(item, chat, *, modelo, tool_mode, temperatura, rep) -> dict:
    r = await chat([{"role": "user", "content": item["prompt"]}], {})   # chat(msgs, opts) → ModelReply (.content, .tool_calls, .usage)
    return {"exito": ok, "fallos": [...], "errores": {"otro": 1}, "detalle": {...}}   # solo «exito» es obligatoria

registrar_suite("ifeval_lite", cargar=cargar, unidad=unidad, version="ifeval-lite-1",   # version entra en tareas_sha y en la caché
                concurrente=True,      # casos independientes → se pueden pedir a la vez al mismo modelo
                por_modo=False,        # True: se mide en cada tool_mode (native/structured); False: una vez con tool_mode «auto»
                coste_s=3.0,           # segundos por unidad (ETA y --estimar)
                umbral=None,           # umbral para las repeticiones adaptativas (None = solo inestables)
                simulado=lambda item: chat_falso)   # opcional: proveedor para --ci
```

- `chat` ya pasa por la `Grabadora` (tokens y tiempos de Ollama por unidad) y por `OllamaBackend` (cerrojo de un solo LLM). Nunca abras
  otro cliente de Ollama dentro de una unidad.
- El tope por unidad (`--tope-unidad`, 600 s) y el tope por suite también se aplican. Fracción del subconjunto rápido: `_externa` (30 %).
- `hm.suites_validas()` lista las propias + las registradas (lo que acepta `--suites`). Tests: `tests/test_lote_banco_rapido.py`.

## Uso normal: `python -m eval.evaluar` (lote EVALUAR-MODOS, 25-11-2026)

Para evaluar modelos ya no hace falta lanzar este banco aparte: `python -m eval.evaluar --modo rapido|completo` (o
`scripts/mac/evaluar-modelos.command`) lo ejecuta como primera parte de cada modelo (perfil rápido o completo), seguido de la escala
pública y las suites propias, y deja un solo informe. Este banco y `banco-modelos.command` quedan como opción avanzada. Ver
`docs/dev/lote-evaluar-modos.md`.

## Energía (LOTE-R5-EVAL)

Dos métricas, definidas en `eval/harness_multi.metricas_energia` y usadas en el marcador y la telemetría:

- **J por 1k tokens generados** (`energia_j_por_1k_tok_gen`): potencia media del SoC (powermetrics CPU+GPU+ANE; sin él, la del
  sistema) × tiempo de generación de Ollama (Σ `eval_duration`) ÷ peticiones a la vez en la ventana (mínimo 1) ÷ tokens generados ×
  1000. Equivale a 1000·P/(tok/s): con 30 W y 100 tok/s, ~300 J.
- **J por tarea** (`energia_j_por_tarea`): energía de la ventana entera (lectura del prompt, herramientas, esperas y reposo incluidos)
  ÷ ítems o unidades.

La antigua «J/1k tok» (`energia_j_por_1k_tokens`, se conserva por unidad) dividía la energía de toda la ventana por tokens de entrada
y salida; en las suites propias, que corren a la vez, además sumaba la misma ventana ~5 veces. Ahora la ventana común se reparte por
el tiempo de modelo de cada suite (`repartir_energia_concurrente`).
