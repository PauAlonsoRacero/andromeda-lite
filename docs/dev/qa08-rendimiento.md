# QA-08 · Rendimiento: línea base y presupuestos medidos
`scripts/qa08_rendimiento.py` (`medir`, `check`, `check-tamanos`, `update`) y `config/perf_budgets.json`.

- Mide con el backend real (uvicorn) y un Ollama falso: arranque hasta `/api/health`, memoria (RSS con hijos) y CPU en reposo, latencia p50/p95 de 6 rutas,
  tiempo al primer token real del chat (se ignora el fragmento vacío inicial) y tamaño de `frontend/dist` (JS total, CSS total, entrada, trozo mayor).
  Registra el hardware (sistema, CPU, núcleos, RAM) y su huella. La mediana de varias repeticiones va con la dispersión.
- Presupuestos **después de medir**, con margen: arranque ×2, memoria ×1,5, CPU ×3, rutas y TTFT ×3, bundle ×1,05, líneas de archivo ×1,05.
- **No se comparan equipos distintos**: los tiempos solo se aplican si la huella coincide (si no, se omiten y se dice). Los tamaños no dependen del equipo.
- Ratchet: `update` no sube presupuestos de tamaño sin `--permitir-subida "motivo"` (queda anotado). Un archivo de código nuevo de más de 800 líneas falla.
  Se excluyen i18n, tests, datos y `public`.
- CI: `python scripts/qa08_rendimiento.py check-tamanos` (sin arrancar nada) y `tests/test_v10_qa08_rendimiento.py::test_presupuestos_en_ci_tamanos_dentro_de_presupuesto`.
- Límite honesto: la «máquina de referencia» registrada es el contenedor de pruebas (2 CPU compartidas, sin Apple silicon); las cifras de tiempo allí son ruidosas
  (dispersión del arranque 0,88 en la medición de partida). Hay que repetir `update` en el equipo de referencia real (p. ej. el Mac) y archivar su hardware. El tiempo al primer
  token es del camino de la app con un modelo falso; no mide ningún modelo real (eso es MOD-03).
