# ART-01 · Contrato de artefactos (17-nov-2026)

Un **artefacto** es un objeto versionado que Andromeda crea y que el usuario y el agente editan juntos. Cinco tipos: `docs`, `slides`, `design`, `data`, `whiteboard`.
Código: `backend/app/artifacts/` · API: `/api/art` · herramientas del agente: `artifact_create|read|patch|export`.

## Formato en disco (`<datos>/artifacts/<id>/`)
- `artifact.json`: `{schema, id (12 hex), type, title, revision, created, updated, untrusted: true, content, assets}`.
- `history/NNNNNN.json`: una por revisión (rutas tocadas, actor `user|agent`, contenido).
- `conflicts/`: parches rechazados por solapamiento, guardados enteros. `assets/`: png, jpg, gif, webp, csv (≤ 5 MB, ≤ 50; `PUT /api/art/{id}/assets/{nombre}` con cuerpo JSON `{"data": "<base64>"}`, porque el middleware de seguridad solo admite JSON o multipart en las escrituras).
- Todas las escrituras son atómicas (`core.version_store.atomic_write`). El identificador no se acepta de fuera con formato libre (12 hex) ni hay rutas relativas en los nombres de asset.

## Revisiones y conflictos
- Un parche es una lista de operaciones `set | add | remove` sobre rutas tipo JSON-Pointer (más operaciones propias de cada tipo: `move_slide`, `edit_element`, `flow`, `connect`), con `base_revision`.
- Con `base_revision` vieja: si las rutas tocadas **no se solapan** con lo cambiado desde entonces, se reaplica solo; si se solapan, se lanza `Conflict` (HTTP 409), el parche queda en `conflicts/` y **no se pierde nada**. `resolve(mine|theirs)` lo cierra.
- Añadir/quitar en una lista cuenta como tocar la lista entera (criterio conservador).
- Restaurar una revisión crea una revisión nueva (la historia nunca se reescribe).
- Límites: 2000 operaciones por parche.

## Contenido no fiable
`untrusted: true` siempre. Cada tipo valida su contenido al crear y al parchear; los exports se **reabren y se comprueban** antes de entregarse; se sirven con `Content-Security-Policy: sandbox`, `X-Content-Type-Options: nosniff` y `Content-Disposition` con `filename*`.
El visor de diseños (`GET /api/art/{id}/frame/{artboard}`) usa CSP por cabecera con `nonce` nuevo por petición, `sandbox allow-scripts` sin `allow-same-origin`, `default-src 'none'`: el iframe no lee el panel, ni `localStorage`, ni llama a `/api`. El panel solo acepta mensajes del propio iframe y con la forma validada (`frontend/src/services/artifactfw.js`).

## Agente
Las cuatro herramientas son de la categoría `artifact` (la lectura es de solo lectura). No funcionan en incógnito. Un conflicto se devuelve al modelo como mensaje «CONFLICTO» con las rutas afectadas para que relea y reintente. Riesgo declarado en `tests/manifests/riesgo_herramientas.json` y en `docs/dev/matriz-permisos.md`.

## Límites y honestidad por tipo
| Tipo | Hace | No hace |
|---|---|---|
| docs | Markdown ↔ bloques; export md, html (escapado), docx, pdf, json (≤ 2 MB) | Tablas complejas, comentarios, control de cambios de Word |
| slides | Desde un esquema; 10+ diapositivas; reordenar; export pptx y pdf (nº de diapositivas verificado) | Animaciones, transiciones, imágenes arrastrables |
| design | Artboards HTML/SVG, tokens `--nombre`, edición por elemento, export html/svg/json | Ejecutar JS, cargar recursos externos, formularios (se **rechazan**, no se limpian). PNG no se genera en servidor |
| data | Widgets bar/line/pie/table/stat con SQL de solo lectura (DuckDB, sin red) sobre CSV/Excel del workspace; consulta y fecha visibles; export csv (con neutralización de fórmulas) y json | Escribir datos, conectarse a bases externas, refresco automático |
| whiteboard | Notas, formas, conectores, grupos (≤ 2000 nodos, 4000 aristas), `flow`/`connect`; export json, svg (escapado), png (verificado) | Edición simultánea en tiempo real de varias personas |
