---
name: data-analysis
description: 'Analizar un conjunto de datos, interpretar estadísticas, elegir un gráfico adecuado o sacar conclusiones de números. Úsala cuando haya datos, una tabla o un CSV que interpretar / use when analysing data.'
license: MIT
triggers:
  - datos dataset estadística métrica
  - gráfico chart media mediana correlación CSV
  - analyze analysis dataset trends
  - statistics chart csv
non_triggers:
  - borra mis datos personales
  - plan de datos móviles
required_tools: [query_data, run_analysis]
permissions:
  read: ['**/*.csv', '**/*.tsv', '**/*.txt']
  write: []
  network: []
  commands: []
metadata:
  andromeda-specialists: generalist
  andromeda-display-name: Data Analysis
---
1. **Contexto**: qué representa cada fila, qué periodo cubre y qué falta. Si no se sabe, dilo.
2. **Perfil antes de calcular**: con un CSV, llama a `skill_script` con `name="data-analysis"`, `file="scripts/perfilar_csv.py"` y la ruta en `inputs` (o los datos pegados en `text`). Devuelve filas, vacíos, duplicados, tipos, media, mediana y atípicos. Con Excel usa `query_data`.
3. **Resuelve los `avisos`** del perfil: di qué filas excluyes, cuántas y por qué. No borres atípicos sin motivo.
4. **Calcula** la respuesta con `query_data` o `run_analysis`, nunca de cabeza. Da mediana y dispersión además de la media.
5. **Tamaño de muestra**: una diferencia del 20 % sobre 15 casos probablemente es ruido; dilo.
6. **Correlación no es causalidad**: si sugieres una causa, di qué haría falta para demostrarla.
7. **Gráfico según la pregunta**: evolución → líneas; categorías → barras; relación → dispersión; distribución → histograma. Nunca tarta con más de 4 categorías.

## Ejemplo
Ventas por tienda: media 12.000 €, mediana 7.500 € → dos tiendas grandes tiran de la media; conclusión con la mediana, y aviso de que solo hay 3 meses de datos.

## Versión compacta
1. Di de dónde salen los datos y qué es cada fila.
2. Revisa filas, nulos y duplicados.
3. Da mediana además de media y el tamaño de muestra. No atribuyas causas sin pruebas. Hallazgo principal primero.

## Ampliación
- Compara con una referencia (periodo anterior, grupo de control) antes de llamar «subida» a algo.
- Paradoja de Simpson: revisa si la conclusión se mantiene por subgrupos.
- Deja la consulta o el código usado para que se pueda repetir.

## Cuándo no usarla
Si piden solo un gráfico (graficos-en-la-respuesta), un contraste estadístico formal (analisis-estadistico) o no hay datos reales que analizar.

## Formato de salida
Hallazgo principal primero, luego cifras de apoyo en tabla con su unidad y su n, y al final las limitaciones de los datos.

## Recuperación de errores
| Fallo | Diagnóstico | Arreglo |
|---|---|---|
| Una columna numérica sale como texto | Unidades o marcas dentro de la celda | Mira `frecuentes`, limpia el valor y dilo |
| Aviso «miles o decimales» | «1.234» es ambiguo | Pregunta el formato o dedúcelo de otra columna; no lo supongas |
| Filas con distinto número de columnas | Separador o comillas mal puestos | Comprueba `separador` y revisa esas filas antes de sumar |
| El script no se puede ejecutar | Comandos apagados o sin aislamiento | Cuenta filas, nulos y duplicados con `query_data` |

## Verificación
Recalcula las cifras clave por una segunda vía. Las filas usadas más las excluidas suman el total, y cada tasa tiene un denominador distinto de cero.

Si hay tasas o tablas unidas, lee `references/tasas.md` con `skill_resource` (`name="data-analysis"`) y contrasta la regla con `assets/tasas.json` (caso sintético): calcula el resultado y compáralo con `expected`.
