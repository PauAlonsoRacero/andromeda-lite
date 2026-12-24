# Entornos: borrado, resultados completos y revisión

Cómo se crea, se borra y se revisa antes de guardar. Amplía [temas y exportación](entornos-temas-y-exportacion.md).

## Qué fallaba

| Lo que se veía | Causa | Ahora |
|---|---|---|
| «Borra el título» y seguía ahí | El borrado se dejaba al modelo, que devolvía el documento sin saber quitar el título del artefacto (vive fuera de los bloques) | `artifacts/gen/erase.py` entiende la petición y borra sin modelo, al instante y con «Deshacer» |
| Un documento de una página, cinco diapositivas cortas | Todo salía de **una** petición al modelo, con el tope de una respuesta | `artifacts/gen/deep.py` pide un plan y después cada parte por separado |
| Blanco con texto negro | El tema era opcional y casi todas las secciones usaban la misma vista | Tema siempre, portada, nueve vistas y ninguna repetida seguida |
| Un Word existente se rehacía entero para cambiar una frase | No había herramienta para editar un archivo de Office | `edit_document` cambia solo la pieza |

## Cómo se crea ahora

1. **Plan.** Tema, título y partes. Sin pedir número: de 9 a 12 diapositivas, o de 5 a 8 apartados. «Breve», «una página» o «5 diapositivas» se respetan.
2. **Partes.** Diapositivas de dos en dos o de tres en tres, un apartado cada vez, una tabla cada vez. Cada una se ve en el lienzo en cuanto está (`artifact.section_ready`).
3. **Revisión obligatoria** (`artifacts/gate.py`): textos de relleno, tareas pendientes, texto que no cabe, solapes, contraste, cifras que se contradicen y títulos repetidos. Lo que se arregla sin modelo se arregla; lo demás se le pide, dos vueltas como mucho. Si el modelo activo ve imágenes, mira además una hoja de contactos.
4. **Sello.** «Revisado antes de guardar: 11 de 11 correctas», o lo que ha quedado pendiente. Es la suma de comprobaciones, no una opinión sobre el contenido.

Si el plan no sale (un modelo muy pequeño), se vuelve a la petición única de antes.

**Cifras.** Si una diapositiva lleva números que no están en lo pedido ni en los archivos adjuntos, se añade «Cifras orientativas» como fuente. En un informe sale un recuadro al principio. Revísalas: un modelo local se las inventa con facilidad.

**Sin razonar.** Los entornos piden al modelo que no razone antes de escribir. Un Gemma 4 en GGUF lo hacía aunque Ollama no lo declare y agotaba los 10 minutos del plan.

## Piezas nuevas

| Encargo | Dónde | Qué hace |
|---|---|---|
| `scope` de skills | `skills/{spec,loader,router}.py` | `scope: env:slides` en el SKILL.md y esa skill solo se ofrece en ese entorno. Sin `scope`, es global. En un entorno solo entran las suyas o la que se pide con «/nombre» |
| `brand_kit.py` | `environments/` | Colores, letras y logotipo de un .pptx, .potx, .docx o .dotx. En Estilo, el mismo botón que copia una captura |
| `surgical_editor.py` | `environments/`, con `surgical_xlsx.py` y `xlsx_rows.py` | Cambiar, meter, quitar, mover, buscar y reemplazar, gráficos e imágenes en archivos de Office |
| `artifact_snapshots.py` | `artifacts/` | Versiones, diferencias por piezas y deshacer o rehacer de esos archivos, sobre el historial que ya tenía la carpeta |
| `chart_forge.py` | `environments/` | Cascada (nativa y editable en Office), y cualquier gráfico o tabla como imagen a 300 ppp |
| `project_sync.py` | `artifacts/` | Gráficos y tablas atados a una hoja o a un panel |
| `artifact_renderer.py` | `environments/` | Páginas a imagen, con un perfil de LibreOffice por proceso, y hoja de contactos |
| `density_guard.py`, `consistency_linter.py` | `environments/` | Partir lo que no cabe; vigilar cifras, títulos y tareas pendientes |
| `visual_brief.py` | `environments/` | Encargo de imagen con paleta, encuadre, hueco para el texto y medidas múltiplo de 64 |
| `export_bundle.py` | `artifacts/` | Exportar › Todo en un .zip: editable, PDF e imágenes |


## Editar un archivo de Office: `edit_document`

La usa el agente. `outline` devuelve las piezas con su id, `apply` las cambia y `undo` lo deshace. Pide el mismo permiso que escribir un archivo.

- Word `p3`, `t1.r2.c1`, `hf1.p1`; PowerPoint `s2`, `s2.5`; Excel `Hoja!B3`, `Hoja!5`, `Hoja!C`. También vale el texto exacto de la pieza; si está en varias, se dice cuáles.
- La negrita, el color y el tamaño se quedan: solo cambian los tramos distintos.
- Entran todas las operaciones o ninguna, y no se guarda un archivo con defectos nuevos.
- Meter o quitar filas corrige fórmulas, nombres, gráficos, formatos condicionales y combinadas. Si una fórmula se quedaría sin dato (#REF!), no se quita la fila y se dice qué celda la usa.
- No se tocan las hojas con tabla dinámica ni las columnas de una tabla de Excel al meter o quitar.

## Datos atados

Al llevar una hoja o un panel a presentación o documento, sus gráficos y tablas quedan atados. También se eligen a mano debajo de una diapositiva de gráfico o tabla. Al guardar la hoja se rehacen el gráfico y, en esa diapositiva, las cifras de tres dígitos o más que citaban el valor anterior. Es una revisión más y se deshace. Si la hoja se borra, el gráfico se queda como estaba.

## Sobre lo seleccionado

Con texto, un campo o una celda marcados salen «Más ejecutivo», «Añadir gráfico» y «Resumir» junto a la caja.

## API

| Ruta | Qué hace |
|---|---|
| `GET /api/studio/{id}/links` | enlaces y orígenes posibles |
| `POST /api/studio/{id}/links` | `{target, source, ref}` ata; sin `source`, suelta; sin `target`, pone al día |
| `GET /api/art/{id}/bundle` | el .zip |
| `POST /api/studio/style/clone` | acepta `file_name` con un archivo de Office |
| `POST /api/images/generate` | acepta `ratio`, `theme`, `brand` y `space` |
| `POST /api/art2/{id}/generate` | eventos nuevos `artifact.section_ready` y `artifact.verified`; `done` lleva `check` |

## Límites

- **Mermaid y D2 a imagen**: no hay motor de Mermaid o D2 dentro de la app; añadirlo pide Chromium o un binario de Go. Los esquemas siguen saliendo de la pizarra (D2 y Excalidraw de ida y vuelta) y de las vistas de línea de tiempo y tarjetas.
- **Editar un Office por piezas** está en el agente, no en una pantalla propia.
- **Más peticiones al modelo.** Una presentación completa son unas seis u ocho en vez de una: tarda más. Por eso se ve avanzar y se puede cancelar.
