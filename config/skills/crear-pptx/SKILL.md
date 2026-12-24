---
name: crear-pptx
description: 'Genera archivos PowerPoint (.pptx) con layouts variados, paleta del tema, notas del orador y gráficos nativos a partir de una especificación JSON. Úsala cuando pidan el resultado como archivo .pptx de PowerPoint / use when the output must be a .pptx PowerPoint file.'
license: MIT
triggers:
  - pptx powerpoint .pptx
  - archivo powerpoint fichero pptx
  - powerpoint file
non_triggers:
  - extrae el texto del pptx
  - abre el pptx adjunto
required_tools: [create_presentation]
permissions:
  read: ['**/*.pptx', '**/*.json']
  write: []
  network: []
  commands: []
---
# Crear un .pptx

1. **Aclara** público, duración (≈ 1 diapositiva por minuto) y qué debe decidir quien la vea.
2. **Escribe la especificación** (SlideSpec) y emite SOLO este JSON:
```json
{"title": "…", "theme": {"primary": "#3B5BDB", "background": "#FFFFFF", "text": "#1F2937"},
 "slides": [{"layout": "title", "title": "…", "subtitle": "…"},
            {"layout": "bullets", "title": "…", "bullets": ["…"], "notes": "lo que dirás"},
            {"layout": "two_columns", "title": "…", "left": ["…"], "right": ["…"]},
            {"layout": "chart", "title": "…", "chart": {"kind": "bar", "categories": ["A", "B"], "series": [{"name": "2026", "values": [3, 5]}]}},
            {"layout": "quote", "title": "…", "quote": "…"}, {"layout": "section", "title": "…"}]}
```
3. **Una idea por diapositiva**, con títulos de ≤ 70 caracteres que afirmen algo («Las ventas crecen un 12 %», no «Ventas»).
4. **Texto que cabe**: ≤ 6 viñetas de ≤ 12 palabras; el detalle va en `notes`. Nunca más de tres diapositivas seguidas de viñetas.
5. **Color**: contraste texto/fondo ≥ 4,5 (WCAG). **Gráficos**: un valor por categoría, ≤ 5 series y ≤ 20 categorías.
6. **Comprueba**: con herramientas, llama a `skill_script` con `name="crear-pptx"`, `file="scripts/validar_pptx.py"` y el JSON en `text`, o el .pptx generado en `inputs`. Corrige hasta `"valido": true`.

Más reglas: [references/checklist.md](references/checklist.md)

## Ejemplo mínimo
Petición: «3 diapositivas sobre Andromeda».
```json
{"title": "Andromeda", "slides": [{"layout": "title", "title": "Andromeda", "subtitle": "IA local en tu Mac"},
 {"layout": "bullets", "title": "Por qué", "bullets": ["Privacidad", "Sin cuotas", "Funciona sin red"], "notes": "Contar el caso de uso"},
 {"layout": "quote", "title": "Idea", "quote": "Tus datos no salen de tu máquina"}]}
```

## Cuándo no usarla
Si piden un documento largo en prosa o una hoja de cálculo.

## Formato de salida
Solo el JSON de presentación descrito arriba, sin texto alrededor. Si solo piden una explicación, responde en el chat sin generar archivos.

## Recuperación de errores
| Fallo | Diagnóstico | Arreglo |
|---|---|---|
| «el texto no cabe en su caja» | Título o viñetas demasiado largos | Acorta y pasa el detalle a `notes`; o parte la diapositiva |
| «cada serie necesita N números» | Falta un valor o viene como texto | Un número por categoría; si falta el dato, quita la categoría y dilo |
| «contraste … con el fondo» | Color claro sobre claro u oscuro sobre oscuro | Vuelve a la paleta por defecto o cambia `text` |
| «layout desconocido» | Nombre inventado | title, bullets, two_columns, chart, quote, section, image o table |

## Verificación
Leyendo solo los títulos se entiende la historia. No anuncies la descarga hasta que el generador confirme el archivo; si falla, di el motivo. Ejemplo reproducible: `examples/entrega.json`.
