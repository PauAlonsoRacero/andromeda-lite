---
name: explorar-datos
description: "Perfilar un dataset: tipos, nulos, duplicados, distribuciones, valores atípicos y primeras hipótesis. Úsala cuando llegue un dataset nuevo y haya que entenderlo antes de analizarlo."
license: MIT
metadata:
  andromeda-triggers: dataset csv explorar datos perfilar nulos duplicados distribución eda análisis exploratorio
  andromeda-display-name: Explorar un conjunto de datos
  andromeda-modes: chat, code
  andromeda-plugin: datos
---
Ejecuta código (sandbox) en vez de estimar. Pasos: forma (filas × columnas), tipos reales, % de nulos por columna, duplicados, rangos y percentiles, valores atípicos y cardinalidad de las categóricas.
Entrega: tabla de calidad por columna, 3–5 observaciones con el número que las respalda y qué limpiar antes de analizar. No saques conclusiones causales de correlaciones.

## Cuándo no usarla
Si piden un gráfico ya definido o un análisis estadístico formal.

## Formato de salida
Resumen del conjunto de datos (filas, columnas, tipos, nulos), hallazgos y preguntas para seguir.

## Verificación
Recalcula recuentos y nulos con una segunda vía y di qué columnas no se pudieron interpretar.
