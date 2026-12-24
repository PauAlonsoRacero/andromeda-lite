# Entornos: temas, esquema, revisión visual y conversión

Cada pieza está una sola vez, en su capa:

| Capa | Carpeta | Qué hay |
|---|---|---|
| Rutas | `routes/studio.py` | `/api/studio` |
| Control | `control_plane/studio.py`, `studio_cli.py` | planificar con un modelo, mejorar en dos vueltas, terminal |
| Artefactos | `artifacts/{aci,assemble,env_bridge,visual,slide_view}.py` | herramientas del agente, montaje, paso entre entornos, medición |
| Motores | `environments/` | temas, esquema, composición, Word, PDF, PowerPoint, Excel, lienzo, pizarra, datos |
| Visión | `vision/` | medición, recorte, comparación, vídeo, complementos |

`environments` y `vision` son hojas: no importan rutas, agente ni artefactos (`scripts/import_graph.py` lo comprueba). La página web sigue siendo el séptimo entorno.

## Cómo se usa

1. **Estilo.** Cinco temas (`config/design_systems/*.json`, formato W3C de tres niveles) y marcas propias. Una captura propone colores y tema; no se guarda hasta pulsar «Guardar». Orden: colores pedidos, marca, tema. El estilo se guarda por valor en el artefacto: borrar una marca no cambia lo ya hecho.
2. **Esquema antes de crear.** El botón de lista junto a la caja pide al modelo un esquema con siete diseños fijos: `hero`, `split_50_50`, `kpi_3col`, `comparison_table`, `timeline`, `data_story` y `quote_full`. Se reordena y se cambia de diseño antes de montar. Nada se guarda hasta «Crear».
3. **Una sola geometría.** `environments/scene.py` coloca cada sección en una rejilla de 12 columnas. La pantalla, el PowerPoint, el PDF y la imagen salen de ahí.
4. **Revisar cómo queda.** Nota de 0 a 10 con contraste, texto que no cabe, solapes, blanco y densidad; antes y después; daltonismo y grises. «Mejorar» corrige y vuelve a medir, dos vueltas como mucho.
5. **Llevar a otro entorno**, con el estilo, la procedencia y la consulta SQL.

## Qué hace cada entorno

| Entorno | Nuevo | Archivos |
|---|---|---|
| Documentos | portada, índice, notas, gráficos nativos en Word, control de cambios real entre dos versiones | pdf, docx, md |
| Presentaciones | se escribe encima de la diapositiva real; gráficos nativos; modo técnico con Touying | pptx, pdf, typ |
| Hojas | formatos, barras, escalas e iconos, gráficos, paneles fijos; edita un Excel existente sin perder tablas dinámicas, segmentadores ni minigráficos | xlsx, csv |
| Diseño | cinco lienzos con marca, distintivos, 1x a 3x, PDF de impresión, quitar el fondo | svg, png, pdf |
| Pizarra | ordenar sin solapes, flechas por esquinas, importar y exportar Excalidraw y D2 con la escena dentro del PNG o SVG | excalidraw, d2, svg, png |
| Datos | perfil del archivo con huella, panel sugerido, cuaderno marimo e informe HTML | py, parquet, html, csv |
| Página | tema en las variables CSS y revisión en 1440, 768 y 390 px | html, zip |

## Herramientas del agente

`env_inspect`, `env_create_blueprint`, `env_patch_section` y `env_visual_check`; exportar es la `artifact_export` que ya existía. Los nombres llevan guion bajo porque las API de modelos no admiten puntos. Pasan por el mismo sistema de permisos. Cambiar una sección se ensaya antes: si tocara cualquier otra, no se aplica.

## API

- `GET /api/studio/catalog` · `GET|POST /brands` · `PUT|DELETE /brands/{id}` · `POST /style/clone`
- `POST /blueprint` · `/blueprint/check` · `/blueprint/relayout` · `/assemble`
- `GET /{id}/check` · `/view` · `/diff` · `/slide` · `/chart?ref=` · `/redline` · `/data/parquet`
- `POST /{id}/improve` (SSE) · `/restyle` · `/send` · `/cut` · `/canvas` · `POST /data/profile`
- `GET /packs` · `POST|DELETE /packs/{id}`

Terminal: `andromeda env …` y `andromeda doctor vision` ([cli.md](cli.md)).

## Complementos

Se descargan solo al pulsar «Instalar», con la red permitida y comprobando su SHA-256. Sin ellos todo funciona:

| Complemento | Licencia | Sin él |
|---|---|---|
| Typst | Apache-2.0 | PDF con reportlab |
| Touying 0.8.1, CeTZ 0.5.3 y Fletcher 0.6.0 (1,5 MB) | MIT · LGPL-3.0 · MIT | la presentación sale como PDF normal |
| RF-DETR Seg nano (38 MB, necesita `onnxruntime`) | Apache-2.0 | recorte por el color del fondo |
| Docling | MIT, instalación manual | pdfplumber o pypdf |
| SAM 3.1 | Meta, instalación manual | RF-DETR o el color del fondo |
| OmniParser v2 | bloqueado: su detector es AGPL-3.0 | cajas numeradas de la propia composición |

Comprobado con los archivos reales: una presentación técnica con los siete diseños compila en menos de un segundo, y RF-DETR reconoce y recorta por la silueta gato, persona, moto y taza en fotos de prueba.

## Límites

- MinerU no se incluye: tiene licencia propia. OmniParser v2 tampoco: su detector es AGPL-3.0.
- Satori y Sharp necesitan Node; TALA, un binario en Go. En su lugar hay un dibujante en Python y un ordenador de diagramas propio, y se exporta `.d2`.
- OpenCV no hace falta: la comparación y el análisis de vídeo usan Pillow y NumPy.
- Las marcas se guardan en los datos de la aplicación (`brand/`), no en `.andromeda/brand/`: sirven para todos los proyectos.
- Las pruebas de interfaz usan `node --test`, como el resto; no hay Vitest.
- MercuryBus, Cedar, DocFoundry y GLiNER-PII no existen en el código y nada depende de ellos.

## Límites

- El control de cambios convierte los enlaces en texto normal.
- Una hoja con errores de fórmula se puede descargar a mano con un aviso; el agente no puede.
- Parquet necesita el extra `duckdb`. Desde el panel solo lleva las filas a la vista, con aviso; el archivo completo sale por `/data/parquet`.
- El panel de datos usa los colores del tema en las dos primeras series.
- Una página sin variables CSS no puede cambiar de tema: hay que pedir que se rehaga.
- Descargar el cuaderno `.py` pide confirmación, como cualquier archivo que se puede ejecutar.

## Probar

```
python -m pytest tests -q -p no:cacheprovider -k "studio"
python -m pytest tests/test_e2e_studio_paneles.py tests/test_e2e_gen_entornos_22dic.py -q -m e2e
cd frontend && npm run lint && npm run build && npm test
```
