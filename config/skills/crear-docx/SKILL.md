---
name: crear-docx
description: 'Genera archivos Word (.docx) a partir de una especificación JSON: títulos, párrafos, listas, tablas e imágenes. Úsala cuando pidan el resultado como archivo .docx de Word / use when the output must be a .docx Word file.'
license: MIT
triggers:
  - docx word .docx
  - microsoft word
  - archivo word fichero word
  - word word file
non_triggers:
  - extrae el texto del docx
  - abre el docx adjunto
required_tools: [create_document]
permissions:
  read: ['**/*.docx', '**/*.json']
  write: []
  network: []
  commands: []
---
# Crear un .docx

1. **Aclara** quién lo lee y qué apartados necesita. No inventes datos: si falta uno, escribe «[pendiente]».
2. **Escribe la especificación** (DocSpec) y emite SOLO este JSON; Andromeda lo convierte en un .docx real:
```json
{"title": "…", "lang": "es", "page_numbers": true,
 "blocks": [{"type": "heading", "level": 1, "text": "…"},
            {"type": "paragraph", "text": "Texto con **negrita** y *cursiva*"},
            {"type": "list", "ordered": false, "items": ["…", {"text": "subpunto", "level": 1}]},
            {"type": "table", "header": ["Col 1", "Col 2"], "rows": [["a", 1]]},
            {"type": "image", "path": "figuras/grafico.png", "alt": "descripción"},
            {"type": "page_break"}]}
```
3. **Estructura**: un heading por apartado, sin saltar niveles (1 → 2 → 3), y párrafos de ≤ 6 líneas.
4. **Tablas** solo para datos comparables: cabecera siempre, ≤ 8 columnas y todas las filas con las mismas.
5. **Imágenes** solo si el archivo ya existe en el proyecto, con `alt`. Nada de Markdown (`# Título`) dentro de `text`.
6. **Comprueba**: con herramientas, llama a `skill_script` con `name="crear-docx"`, `file="scripts/validar_docx.py"` y el JSON en `text`, o el .docx generado en `inputs`. Corrige hasta `"valido": true`.

Lista de comprobación larga (solo si hace falta): [references/checklist.md](references/checklist.md)

## Ejemplo mínimo
Petición: «acta de la reunión del lunes con dos acuerdos».
```json
{"title": "Acta de reunión — lunes", "lang": "es", "blocks": [
 {"type": "heading", "level": 1, "text": "Asistentes"}, {"type": "paragraph", "text": "Pau, Marta y Luis."},
 {"type": "heading", "level": 1, "text": "Acuerdos"},
 {"type": "list", "ordered": true, "items": ["Publicar la versión el viernes.", "Revisar los tests de memoria."]}]}
```

## Cuándo no usarla
Si el resultado va en la conversación o basta un texto; si piden otro formato (PDF, Markdown).

## Formato de salida
Solo el JSON DocSpec descrito arriba, sin texto alrededor. Si solo piden una explicación, responde en el chat sin generar archivos.

## Recuperación de errores
| Fallo | Diagnóstico | Arreglo |
|---|---|---|
| «salta del nivel 1 al 3» | Falta el heading intermedio | Baja el nivel o añade el apartado que falta |
| «N columnas y se esperaban M» | Fila incompleta o con celdas de más | Iguala la fila a la cabecera; usa `null` para un dato que falta |
| «Markdown dentro de text» | Bloque del tipo equivocado | Pártelo en heading, list, table o code |
| Falta la imagen en el documento | La ruta no existe en el proyecto | Quita el bloque o pide el archivo |

## Verificación
El JSON es válido, los títulos van en orden y las tablas cuadran. No anuncies la descarga hasta que el generador confirme el archivo; si falla, di el motivo. Ejemplo reproducible: `examples/entrega.json`.
