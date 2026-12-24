# Matriz de permisos del agente (HAR-01)

**Documento GENERADO** por `scripts/permission_matrix.py` desde `agent/permissions.PermissionEngine`. No lo edites a mano: `python scripts/permission_matrix.py`. La prueba `tests/test_v10_har01_matriz.py` falla si no coincide.

Decisión con argumentos neutros dentro del workspace (`allow` = sin preguntar, `ask` = pide aprobación, `deny` = bloqueado). Las reglas declarativas del proyecto (`policy.yaml`), el contenido externo (Regla de Dos) y las rutas fuera del workspace o sensibles cambian la decisión caso a caso: ver `docs/dev/adr-sec07-permisos.md`. `web_search` pasa a `allow` cuando el usuario consiente la búsqueda web; `fetch_url`, cuando el dominio ya se aprobó. `cli` decide por comando con su propio motor (H4, `mcp/cli_policy`): una orden sin perfil (como la neutra, `ls`) se bloquea, las consultas de solo lectura de su lista van sin preguntar y el resto pide aprobación.

| Herramienta | Categoría | Riesgo | Externa | ask | accept_edits | plan |
|---|---|---|---|---|---|---|
| `apply_patch` | files | destructive |  | ask | allow | deny |
| `artifact_check` | artifact | read |  | allow | allow | allow |
| `artifact_create` | artifact | modify |  | ask | ask | deny |
| `artifact_export` | artifact | modify |  | ask | ask | deny |
| `artifact_patch` | artifact | modify |  | ask | ask | deny |
| `artifact_read` | artifact | read |  | allow | allow | allow |
| `artifact_templates` | artifact | read |  | allow | allow | allow |
| `buscar_en_documentos` | documents | read | sí | allow | allow | allow |
| `cli` | cli | network | sí | deny | deny | deny |
| `command_output` | exec | read |  | allow | allow | allow |
| `command_stop` | exec | modify |  | ask | ask | deny |
| `context_stats` | files | read |  | allow | allow | allow |
| `copy` | files | modify |  | ask | allow | deny |
| `create_document` | files | modify |  | ask | ask | deny |
| `create_presentation` | files | modify |  | ask | ask | deny |
| `current_time` | files | read |  | allow | allow | allow |
| `delete` | files | destructive |  | ask | ask | deny |
| `edit_document` | files | modify |  | ask | ask | deny |
| `edit_file` | files | destructive |  | ask | allow | deny |
| `edit_memory` | memory | modify |  | allow | allow | deny |
| `env_create_blueprint` | artifact | modify |  | ask | ask | deny |
| `env_inspect` | artifact | read |  | allow | allow | allow |
| `env_patch_section` | artifact | modify |  | ask | ask | deny |
| `env_visual_check` | artifact | read |  | allow | allow | allow |
| `fetch_url` | web | network | sí | ask | ask | ask |
| `find_files` | files | read |  | allow | allow | allow |
| `find_symbol` | code | read |  | allow | allow | allow |
| `generate_image` | files | modify |  | ask | ask | deny |
| `grafo_proyecto` | code | read |  | allow | allow | allow |
| `grep_en_documentos` | documents | read | sí | allow | allow | allow |
| `leer_documento` | documents | read | sí | allow | allow | allow |
| `list_dir` | files | read |  | allow | allow | allow |
| `memory_create` | memory | modify |  | allow | allow | deny |
| `memory_edit` | memory | modify |  | allow | allow | deny |
| `memory_forget` | memory | modify |  | allow | allow | deny |
| `memory_read` | memory | read |  | allow | allow | allow |
| `memory_replace` | memory | modify |  | allow | allow | deny |
| `memory_search` | memory | read |  | allow | allow | allow |
| `memory_view` | memory | read |  | allow | allow | allow |
| `memory_write` | memory | modify |  | allow | allow | deny |
| `move` | files | destructive |  | ask | allow | deny |
| `query_data` | data | read |  | allow | allow | allow |
| `read_doc_chunk` | documents | read |  | allow | allow | allow |
| `read_document` | documents | read | sí | allow | allow | allow |
| `read_file` | files | read |  | allow | allow | allow |
| `read_image` | files | read | sí | allow | allow | allow |
| `read_symbol` | code | read |  | allow | allow | allow |
| `read_tool_result` | files | read |  | allow | allow | allow |
| `run_analysis` | exec | execute |  | ask | ask | deny |
| `run_command` | exec | execute |  | ask | ask | deny |
| `search_chats` | chats | read |  | allow | allow | allow |
| `search_docs` | documents | read |  | allow | allow | allow |
| `search_files` | files | read |  | allow | allow | allow |
| `subagent_run` | subagent | execute |  | ask | ask | deny |
| `thread_checklist` | threads | read |  | allow | allow | allow |
| `thread_decision` | threads | read |  | allow | allow | allow |
| `thread_inbox` | threads | read | sí | allow | allow | allow |
| `thread_list` | threads | read |  | allow | allow | allow |
| `thread_read` | threads | read | sí | allow | allow | allow |
| `thread_rename` | threads | read |  | allow | allow | allow |
| `thread_spawn` | threads | modify |  | ask | ask | deny |
| `thread_status` | threads | read |  | allow | allow | allow |
| `thread_tell` | threads | read |  | allow | allow | allow |
| `update_plan` | plan | read |  | allow | allow | allow |
| `web_search` | web | network | sí | ask | ask | ask |
| `write_file` | files | destructive |  | ask | allow | deny |

66 herramientas. Invariantes comprobadas por la prueba: en `plan` nada con efectos se permite sin preguntar; lo de solo lectura nunca se bloquea; `execute` (comandos) y `delete` nunca se permiten sin preguntar en ningún modo; `accept_edits` acepta sin preguntar las ediciones de archivos (write/edit/copy/move) y nada más con riesgo; `network` siempre pregunta.
