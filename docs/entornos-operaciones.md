# Entornos: operaciones

## Un solo camino para cambiar un artefacto

`artifacts/contract.py` define las operaciones de cada entorno. Los campos desconocidos o de otro tipo se rechazan con un mensaje que dice cuál falla. El lote entero se aplica o no se aplica nada.

| Entorno | Operaciones |
|---|---|
| Documentos | `insert_block` `update_block` `delete_block` `reorder` |
| Presentaciones | `add_slide` `update_slide` `delete_slide` `reorder` `set_notes` |
| Hojas | `set_cell` `set_formula` `add_row` `format_range` |
| Diseño | `add_node` `update_node` `delete_node` `update_style` `align` |
| Datos | `add_widget` `update_widget` `remove_widget` |
| Página | `set_html` `replace_text` |
| Pizarra | `add_node` `update_node` `delete_node` `group` |

Siguen valiendo `set`, `add`, `remove` y `cell_set`. Insertar una fila en una hoja desplaza las referencias de las fórmulas, también las de otras pestañas.

**Reparación.** Solo para parches del asistente (`actor: "agent"`): JSON entre ``` o con comas de más, alias de `op`, rutas escritas de otra forma, valores con el tipo cambiado. Es determinista, hace dos pasadas como máximo y ensaya el resultado sobre una copia. Un JSON cortado no se completa.

## API

- `POST /api/art/{id}/undo` y `/redo`, cuerpo opcional `{"base_revision": n}`. 409 con la versión actual si el artefacto cambió; 400 si no hay nada que deshacer. Se guardan 100 pasos.
- `POST /api/art2/{id}/assist` acepta además `target` (la selección) y `lang`, y añade a la respuesta `ops`, `preview`, `base_revision`, `skipped`, `left` y `reason`. No cambia nada: se aplica con `/patch`.
- `GET /api/models/active` incluye los modelos de los servidores locales compatibles con OpenAI declarados en `config/providers.yaml`.

## Motores

`providers/compat_chat.py` lleva el agente a esos servidores. Un proveedor remoto queda fuera a propósito: el agente envía archivos y resultados de herramientas. Si el modelo elegido ya no está, el entorno usa el primero disponible y lo dice; si no hay ninguno, vuelve a mirar durante unos segundos antes de avisar.

## Límites

- Las utilidades que solo explican (explicar una hoja, el esquema de una presentación) devuelven texto, sin «Aplicar».
- Un documento largo se procesa hasta donde cabe; el panel dice cuántos textos quedan fuera.
- El PDF omite los emojis y avisa; en PNG salen como un recuadro. No hay una fuente de emojis incluida.
- El chat con servidores compatibles con OpenAI recibe la respuesta de una vez, sin texto progresivo.
- Los resultados se han probado con modelos simulados. Falta la prueba con modelos reales y en la app de macOS (WKWebView).

## Pruebas

`tests/test_hf122_*.py`, `tests/test_environments_e2e.py`, `frontend/test/hf122_entornos.test.mjs` y `andromeda studio env-test`.
