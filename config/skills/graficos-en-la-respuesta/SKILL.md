---
name: graficos-en-la-respuesta
description: Dibuja un gráfico (barras, líneas, circular o dispersión) o una animación dentro de la respuesta cuando piden visualizar, graficar, animar o comparar números.
license: MIT
metadata:
  andromeda-triggers: gráfico grafica graficar gráfica diagrama de barras barras líneas circular tarta dispersión visualiza visualizar representa dibuja comparar evolución chart graph plot bar line pie scatter visualize animación animar animate
  andromeda-specialists: generalist, data-analysis
  andromeda-display-name: Gráficos en la respuesta
---
Cuando haya datos numéricos que se entiendan mejor dibujados, incluye UN bloque de código con el lenguaje `chart` y JSON válido (sin comentarios ni comas finales). Andromeda lo dibuja; si el JSON no cumple el formato, se verá como código.

Formato:

```chart
{"type":"bar","title":"Ventas por trimestre","unit":"€","labels":["T1","T2","T3"],"series":[{"name":"2025","values":[120,150,90]},{"name":"2026","values":[130,170,110]}]}
```

- `type`: `bar`, `line`, `pie` o `scatter`.
- `bar` y `line`: `labels` (eje X) y, en cada serie, `values` con **tantos números como etiquetas**. Hasta 6 series y 60 etiquetas.
- `pie`: una sola serie, valores positivos, hasta 12 sectores.
- `scatter`: sin `labels`; cada serie lleva `points`: `[{"x":1,"y":2}, …]` (hasta 200).
- Opcionales: `title` (la conclusión: «El T2 fue el mejor trimestre», no «Ventas»), `unit` (corto, p. ej. `%` o `€`), `xLabel`, `yLabel`, `xUnit`.
- `annotations`: `[{"kind":"target","value":160,"text":"Objetivo"},{"kind":"event","at":"T2","text":"Campaña"}]`. También `line`, `anomaly` y `range` (con `from` y `to`).
- `band`, solo en `line`: `{"kind":"ci95","series":0,"lower":[…],"upper":[…]}`. `kind` es `ci95`, `se`, `pi95` o `range`; di cuál es, no lo supongas.

Si los datos están en un archivo del proyecto, no copies las cifras: declara `source` en vez de `labels` y `series`. Andromeda las calcula cuando la persona pulsa «Cargar datos»:

```chart
{"type":"bar","title":"Ventas por región","unit":"€","source":{"file":"ventas.csv","x":"region","y":"importe","agg":"sum"}}
```

`agg`: `sum`, `avg`, `count`, `min` o `max`. Filtros: `"where":[{"col":"año","op":"=","value":2026}]`. Usa nombres de columna que hayas visto.

Para animar un concepto, un bloque `motion`: `{"concept":"fourier","params":{"n":5}}`. Conceptos y escenas propias: lee `references/animaciones.md` con `skill_resource` (`name="graficos-en-la-respuesta"`).

Reglas: usa solo datos que te hayan dado o que hayas calculado a la vista; no inventes cifras. Después del gráfico escribe 1–2 frases con la conclusión. Si faltan datos para graficar, pídelos en vez de rellenar.

## Cuándo no usarla
Si los datos no son numéricos, hay una sola cifra, o piden una imagen o un archivo de gráfico.

## Formato de salida
El bloque de gráfico descrito arriba con título, ejes y series nombradas, más una frase con la conclusión.

## Verificación
Comprueba que los números del gráfico son los de la fuente y que las etiquetas llevan unidades.
