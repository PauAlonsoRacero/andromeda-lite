---
name: hoja-de-calculo
description: "Diseña hojas de cálculo útiles: datos tabulares limpios, fórmulas en lugar de valores a mano, totales y formato legible. Úsala cuando haya que pensar columnas, fórmulas o un seguimiento; para volcar a Excel una tabla ya hecha basta crear-xlsx."
license: MIT
metadata:
  andromeda-triggers: fórmulas totales seguimiento tabla de seguimiento columnas control de gastos
  andromeda-display-name: Hoja de cálculo
  andromeda-modes: chat
  andromeda-plugin: documentos
---
Diseña la tabla antes de generarla: una fila por registro, una columna por campo, encabezados claros con unidades («Importe (€)»). Sin celdas combinadas en los datos.
Incluye fórmulas en vez de valores calculados a mano (totales, medias, porcentajes) y explica cuáles. Formato: números con separadores, fechas en ISO o el formato local, primera fila fija.
Genera el archivo con la herramienta de documentos (xlsx). Si los datos vienen de un archivo, comprueba filas vacías, duplicados y tipos antes de escribir.

## Cuándo no usarla
Si no hay datos tabulares o basta una tabla en la respuesta.

## Formato de salida
Estructura de hojas, columnas con su tipo y fórmulas.

## Verificación
Comprueba que las fórmulas apuntan a celdas existentes y que cada columna tiene un único tipo de dato.
