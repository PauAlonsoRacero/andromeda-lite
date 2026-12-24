---
name: crear-xlsx
description: 'Crea hojas de cálculo Excel (.xlsx) con tipos reales, formatos, filas congeladas, fórmulas declaradas y gráficos a partir de una especificación JSON. Úsala cuando pidan una hoja de cálculo, un presupuesto o una tabla en Excel / use when creating an Excel spreadsheet.'
license: MIT
triggers:
  - xlsx excel hoja de cálculo
  - presupuesto en excel
  - spreadsheet tabla excel workbook
non_triggers:
  - extrae los datos del excel
  - abre el excel adjunto
required_tools: [create_document]
permissions:
  read: ['**/*.xlsx', '**/*.json']
  write: []
  network: []
  commands: []
---
# Crear un .xlsx

1. **Decide las hojas**: una por tema, con nombres de ≤ 31 caracteres sin `[]:*?/\`. Más de 50 columnas: divide.
2. **Escribe la especificación** (SheetSpec) y emite SOLO este JSON:
```json
{"sheets": [{"name": "Ventas", "header": ["Producto", "Unidades", "Precio"], "freeze_header": true,
             "rows": [["Lápiz", 42, 1.5], ["Papel", 10, 2], ["Total", {"formula": "=SUM(B2:B3)"}, null]],
             "formats": {"C": "#,##0.00 €"},
             "chart": {"kind": "bar", "title": "Unidades", "x_col": 1, "y_cols": [2]}}]}
```
3. **Números como números** (42, 1.5), nunca «42 €»: la unidad va en `formats`. Fechas «2026-11-10» con formato `yyyy-mm-dd`.
4. **Fórmulas declaradas** con `{"formula": "=SUM(B2:B9)"}`: SUM, AVERAGE, MIN, MAX o COUNT sobre un rango. La cabecera es la fila 1 y los datos empiezan en la 2; la celda del total no entra en su propia suma.
5. **Cada fila** tiene tantas celdas como la cabecera; `null` para un hueco. Una columna, un tipo de dato.
6. **Comprueba**: con herramientas, llama a `skill_script` con `name="crear-xlsx"`, `file="scripts/validar_xlsx.py"` y el JSON en `text`, o el .xlsx generado en `inputs`. Corrige hasta `"valido": true`.

Más reglas: [references/checklist.md](references/checklist.md)

## Ejemplo mínimo
Petición: «gastos de octubre por categoría con total».
```json
{"sheets": [{"name": "Octubre", "header": ["Categoría", "Importe"], "freeze_header": true,
  "rows": [["Comida", 220], ["Transporte", 45.5], ["Total", {"formula": "=SUM(B2:B3)"}]], "formats": {"B": "#,##0.00"}}]}
```

## Cuándo no usarla
Si no hay datos tabulares o basta una tabla en la respuesta.

## Formato de salida
Solo el JSON de hoja de cálculo descrito arriba, sin texto alrededor. Si solo piden una explicación, responde en el chat sin generar archivos.

## Recuperación de errores
| Fallo | Diagnóstico | Arreglo |
|---|---|---|
| «fórmula escrita como texto» | Falta el objeto `{"formula": …}` | Declárala; como texto queda literal por seguridad |
| «la fórmula se incluye a sí misma» | El rango llega a la fila del total | Termina el rango en la última fila de datos |
| «el rango se sale de los datos» | Se contó mal la cabecera | Con cabecera, la primera fila de datos es la 2 |
| «fórmula no admitida» | Función fuera de la lista | Calcula el valor y ponlo como número, y dilo en la cabecera |

## Verificación
Cada fórmula apunta a celdas con datos y cada columna tiene un único tipo. No anuncies la descarga hasta que el generador confirme el archivo; si falla, di el motivo. Ejemplo reproducible: `examples/entrega.json`.
