# Andromeda CLI — Guía de uso

## Instalación

### Windows
```powershell
cd cli
.\install-cli.ps1
# Reinicia PowerShell
```

### macOS / Linux
```bash
cd cli
chmod +x install-cli.sh
./install-cli.sh
# Reinicia el terminal
```

## Uso básico

```bash
# Pregunta directa
andromeda "¿qué hace asyncio.gather()?"

# Con archivo
andromeda "revisa este código" --file main.py

# Con pipe
cat error.log | andromeda "¿qué significa este error?"
git diff | andromeda "escribe el commit message"
cat requirements.txt | andromeda "¿hay dependencias desactualizadas?"

# Generar y ejecutar código
andromeda "escribe un script que liste los procesos que usan más CPU" --execute

# Modo interactivo
andromeda --shell
```

## Uso avanzado

```bash
# Modelo concreto (Andromeda Lite es de un solo modelo)
andromeda "optimiza esta query SQL" --model qwen3:8b

# Con herramientas MCP
andromeda --mcp "lee el archivo README.md y resúmelo"
andromeda --mcp "busca issues abiertos en mi repo"
andromeda --mcp "ejecuta los tests y dime si pasan"

# Output JSON para scripts
andromeda "analiza esto" --json | jq .response

# URL personalizada
andromeda "hola" --url http://mi-servidor:8000
```

## Integración con el flujo de trabajo

### Git hooks
```bash
# .git/hooks/prepare-commit-msg
git diff --cached | andromeda "escribe un commit message conciso" --no-stream
```

### VS Code task
```json
{
  "label": "Ask Andromeda",
  "type": "shell",
  "command": "andromeda \"${input:question}\" --file ${file}"
}
```

### PowerShell aliases útiles
```powershell
# En tu $PROFILE
function review { andromeda "revisa este código y sugiere mejoras" --file $args[0] }
function explain { andromeda "explica este código línea a línea" --file $args[0] }
function test-gen { andromeda "genera tests unitarios completos" --file $args[0] --execute }
function commit-msg { git diff --cached | andromeda "escribe el commit message" }
```

## Variables de entorno

```bash
ANDROMEDA_URL=http://localhost:8000  # URL del backend (default)
GITHUB_TOKEN=ghp_xxx                 # Para servidor MCP de GitHub
BRAVE_API_KEY=xxx                    # Para búsqueda web MCP
```

## Descubrimiento del backend y `serve` (1.3, F69)

El backend publica `~/.andromeda/runtime.json` (0600) al arrancar y lo borra al cerrar (solo si es suyo):
`version`, `api_version`, `port`, `url`, `pid`, `instance_id`, `token`, `mode` (`desktop`/`headless`), `started_at`.
También mantiene `session.json` para CLIs anteriores. El CLI usa `runtime.json` primero y descarta cualquier archivo
cuyo proceso ya no exista.

- `andromeda serve [--no-ui] [--port N]`: backend sin ventana sobre los mismos datos. Si ya hay uno vivo, solo dice dónde está (un único dueño del SQLite).
- Autoarranque: si no hay backend y no diste `--url`/`ANDROMEDA_URL`, el CLI arranca uno sin interfaz y lo cierra al terminar (`--keep` lo deja vivo).
- Desactivarlo: `--no-autostart` o `ANDROMEDA_NO_AUTOSTART=1`.


## Uso en scripts y CI (1.3)

```bash
andromeda -p "resume esto" --output-format json < notas.txt      # una línea JSON en stdout
andromeda -p "..." --output-format stream-json                    # un evento JSON por línea
```

- Con `-p` y `json`/`stream-json`, **stdout solo contiene JSON**; avisos y progreso van a stderr.
- `stream-json`: primero `{"type":"system","subtype":"init",...,"capabilities":[...]}`, luego `stream_event`/`text_delta`,
  y al final `{"type":"result",...}`. Un fallo sale como evento `{"type":"error","code":N}` y después el `result` con `is_error`.
- `result` incluye `result`, `model`, `request_id`, `usage`, `errors` y `exit_code`. No hay `session_id` ni
  `structured_output` todavía (no hay sesiones del CLI ni JSON-schema); no se inventan.
- Entrada estándar: tope de 10 MB; si no llega el cierre de la tubería, se avisa por stderr.

| Código | Significado |
|---|---|
| 0 | correcto |
| 1 | error del turno |
| 2 | uso incorrecto (argumentos, entrada demasiado grande) |
| 3 | backend o modelo no disponible |
| 130 / 143 | Ctrl+C / SIGTERM |

## Subórdenes (1.3)

- `andromeda doctor [--json]` — diagnóstico (Python, datos, backend, versión, Ollama, token, PATH, terminal). Sale 1 si algo falla.
- `andromeda config list|set|trust|path` — configuración por capas: defecto < `~/.andromeda/cli.json` < `./.andromeda/settings.json`
  (solo si la carpeta es de confianza: `--trust` o `config trust`; **un proyecto solo puede endurecer**, no relajar) < entorno
  (`ANDROMEDA_MODEL`, `ANDROMEDA_OUTPUT_FORMAT`, `ANDROMEDA_NO_STREAM`, `ANDROMEDA_NO_AUTOSTART`, `ANDROMEDA_PERMISSION_MODE`) < opciones.
  `permission_mode` se envía al backend con `--agent` (ver más abajo).
- `andromeda import claude|codex|gemini|cursor [--dry-run] [--force] [--skills] [--mcp]` — por defecto copia solo las instrucciones (CLAUDE.md, AGENTS.md,
  GEMINI.md, .cursorrules) a `ANDROMEDA.md`, sin pisar uno existente sin `--force`. Con `--skills` instala las skills que pasen el validador
  (sin seguir enlaces simbólicos, máx. 5 MB; los scripts quedan **desactivados**). Con `--mcp` guarda los servidores MCP **desactivados y sin aprobar**:
  los valores de sus variables de entorno **no se copian** (solo los nombres), los remotos (URL) se descartan, y un paquete de `npx`/`uvx` sin versión
  exacta no se puede activar. `--dry-run` enseña todo sin cambiar nada. No se ejecuta nada al importar.
- `andromeda mcp list|approve ID|remove ID` — revisa y aprueba los servidores importados. Aprobar muestra el **comando exacto** y exige la huella
  (`--fingerprint`, sin terminal) o tu confirmación (con terminal); si el comando cambia, la aprobación se pierde. Activarlo es un paso aparte (Ajustes → Conectores).
- `andromeda completion bash|zsh|fish|powershell` — script de autocompletado.

## Servidor MCP de Andromeda (1.3)

`andromeda mcp-serve` expone Andromeda a otro cliente MCP por stdio. Solo hay herramientas **de lectura**, todas con
`readOnlyHint: true`: `andromeda_status`, `andromeda_list_conversations`, `andromeda_get_conversation`,
`andromeda_search_memory`, `andromeda_list_files`, `andromeda_read_file`. No escribe, no borra, no ejecuta.

- Las memorias con temas sensibles **no se devuelven**; solo con `--include-sensitive` (consentimiento al lanzarlo).
- Usa el token de sesión de `runtime.json`; si el backend no está en marcha, las herramientas responden con `isError`.
- Los resultados son datos de tu máquina: el cliente que los reciba debe tratarlos como contenido, no como instrucciones.

Ejemplo de configuración en un cliente: `{"command": "andromeda", "args": ["mcp-serve"]}`.
Versiones de protocolo que negocia: 2025-06-18, 2025-03-26 y 2024-11-05.

## Agente ACP para editores (1.3)

`andromeda acp` habla el Agent Client Protocol (v1, JSON-RPC por stdio, un mensaje por línea) para que un editor compatible use
Andromeda como agente de **chat** con acciones explícitas. Contrastado con la documentación pública de ACP y probado con un editor simulado; **no probado con un editor real**.

- Soporta `initialize`, `authenticate` (vacío), `session/new`, `session/prompt` (con `session/update` → `agent_message_chunk`) y `session/cancel`
  (responde `stopReason: "cancelled"`, no un error). El historial se guarda por sesión, en memoria.
- **Archivos y terminal del editor (si los declara en `initialize`):** el modelo sigue siendo solo chat; tú disparas las acciones con órdenes que el editor
  anuncia (`available_commands_update`):
  - `/read ruta` lee el archivo **a través del editor** (ve lo que aún no has guardado) y lo añade al contexto. Los enlaces/recursos adjuntos al prompt se leen igual.
  - `/apply ruta [n]` escribe el último bloque de código de la respuesta (o el n-ésimo) con `fs/write_text_file`, **tras `session/request_permission` con el diff**.
  - `/run comando` lo ejecuta en el **terminal del editor** (`terminal/create`…), tras pedir permiso; Andromeda evalúa antes el comando (`/api/agent/assess`: lo peligroso
    se rechaza sin preguntar, lo arriesgado se avisa en el permiso). La salida queda en el historial. **Ese comando corre en tu terminal, sin el aislamiento de `run_command`.**
  - Solo rutas dentro de la carpeta de la sesión (sin `..`) y nunca archivos que parezcan secretos (`.env`, claves, `.ssh`…). Máx. 60 000 caracteres por archivo.
  - Tampoco monta los servidores MCP del cliente, ni declara imagen/audio. No carga sesiones antiguas.
- Cancelar deja de enviar texto al editor, pero la generación del modelo en el backend no se interrumpe (límite conocido).
- Stdout lleva solo mensajes ACP; los errores del backend salen como error JSON-RPC (-32603).

## Agente por CLI y permisos (1.3)

`andromeda --agent "..." [--permission-mode ask|accept-edits|dont-ask|plan]` usa el mismo agente que la app (herramientas, permisos y puntos de control viven en el backend).

- `ask` (por defecto): lo que tiene efectos pide aprobación. **Con terminal** el CLI te pregunta `[s/N]` y muestra la vista previa; **sin terminal**
  (tubería, CI, `-p`) toda aprobación se **deniega** y queda en `permission_denials` del resultado.
- `accept-edits`: el backend acepta las ediciones de archivos del proyecto; lo demás sigue pidiendo aprobación (y, sin terminal, se deniega).
- `dont-ask`: para CI y tareas programadas. Lo permitido se hace y lo que preguntaría se **deniega** sin esperar. La interfaz no lo ofrece.
- `plan`: solo lectura; el backend rechaza cualquier acción con efectos.
- Ctrl+C cancela el trabajo en el backend (130). En `stream-json` solo salen nombres y estados de las herramientas, nunca argumentos ni resultados.
- El proyecto (`./.andromeda/settings.json`) solo puede mover `permission_mode` hacia `plan`, nunca hacia más permisivo.

## Aislamiento de `run_command` y tareas con herramientas

- `run_command` (apagado por defecto) corre dentro de **bubblewrap** en Linux si está instalado: escribe solo en la carpeta del proyecto, sin red y sin ver tu carpeta personal.
  Sin bubblewrap usa `unshare` (solo bloquea la red). En macOS se usa Seatbelt y en Windows un objeto Job (solo contiene procesos y memoria): ambos **sin probar en esos sistemas**.
  `GET /api/agent/sandbox` o `andromeda doctor` muestran lo que se aplica. `ANDROMEDA_SANDBOX=off|required`, `ANDROMEDA_SANDBOX_NET=1` para permitir red.
- Las tareas programadas pueden leer (`tools=read`) o leer y escribir (`tools=act`) archivos; escribir exige una concesión: `POST /api/schedules/{id}/grant {"minutes": 5..1440}`
  (se revoca con `DELETE …/grant` y al editar el prompt o las herramientas).


## Diagnóstico y evaluación

```bash
andromeda doctor                    # comprueba CLI, backend y Ollama
andromeda doctor --model qwen3:8b   # además: ¿este modelo llama bien a las herramientas? (veredicto fiable / irregular / demasiado pequeño)

andromeda eval --list               # baterías integradas
andromeda eval smoke -m qwen3:8b    # tareas con reglas deterministas; guarda el JSON en la carpeta de datos
andromeda eval mi_bateria.json --repeat 3 --baseline anterior.json   # sale con 1 si alguna tarea empeora
```

Formato de una batería: `{"name": "...", "tasks": [{"id": "x", "kind": "chat|agent", "prompt": "...", "checks": [{"contains": "texto"}, {"max_tool_calls": 0}]}]}`.
Reglas: `contains`, `not_contains`, `regex`, `min_chars`, `max_chars`, `tool_called`, `tool_not_called`, `max_tool_calls`.
Las tareas `agent` se ejecutan en modo plan (solo lectura) y toda aprobación se deniega. Un error de ejecución no cuenta como fallo del modelo.

## Subcomandos del maestro (P16, P42, P8/P66)
| Orden | Qué hace | Salida |
|---|---|---|
| `andromeda run "<tarea>" [--sandbox workspace\|none] [--approval ask\|accept-edits\|plan\|never] [--network off\|on] [--model M] [--level low\|mid\|high\|ultra] [--json]` | el mismo bucle del agente y los mismos permisos que la app, sin interfaz; sin red por defecto | 0 ok · 1 error · 2 acción denegada · 3 límite alcanzado |
| `andromeda doctor` | además: OLLAMA_HOST en 0.0.0.0, FLASH_ATTENTION, KV_CACHE_TYPE, num_ctx efectivo, embeddings, bind de la API, AUTH_REQUIRED, permisos de mcp_secrets.json, conectores sin versión fijada | 0 / 1 |
| `andromeda skill lint [<ruta\|nombre>\|--all] [--strict] [--forge] [--json]` · `andromeda skill eval [<skill>]` | linter y activación de skills (`skills` también vale) | 0 / 1 |
| `andromeda skill overlap [<skill\|carpeta>] [--semantic <modelo>] [--json]` | skills que se pisan: vocabulario, disparadores y, con `--semantic`, embeddings del Ollama local | 0 / 1 · 2 uso |
| `andromeda skill ablate <skill> [--model M] [--runs 3] [--out informe.json] [--no-record] [--catalog]` | mide cada caso con y sin la skill; concede o retira el sello `verified`. Sin `--model`, solo la activación | 0 sello · 1 sin sello · 2 uso |
| `andromeda plugin smoke [<id>]` | prueba de humo de los plugins propios | 0 / 1 / 2 |
| `andromeda plugin validate <carpeta>` · `install <marketplace.json>/<nombre>` · `authorize` · `activate [--project]` · `review --accept\|--reject` · `rollback` · `list` | paquetes: instalar ≠ autorizar ≠ activar | 0 / 1 / 2 |
| `andromeda mcp add <nombre> --command "…"` · `list` · `approve` · `test [<id>]` · `pin` · `remove` | conectores: añadir queda pendiente; `pin` falla si alguno no fija versión | 0 / 1 |
| `andromeda audit verify [--json]` | comprueba la cadena de hashes de los registros de auditoría | 0 / 1 |
| `andromeda memory compact-parquet [--days N] [--dry-run] [--json]` | archiva en Parquet (int8, Zstd) los vectores de recuerdos sustituidos hace más de N días (30). Necesita el extra `duckdb` | 0 / 1 |
| `andromeda viz validate <archivo.md\|json\|-> [--json]` | comprueba los gráficos de una respuesta y dice qué falta | 0 / 1 |
| `andromeda viz data <archivo> --x COL [--y COL] [--agg sum\|avg\|count\|min\|max] [--type bar\|line\|pie] [--out f.xlsx\|pptx\|docx\|csv\|py]` | calcula un gráfico desde CSV, Excel, JSON o Parquet, sin modelo | 0 / 1 |
| `andromeda viz measure --model M [--runs 3] [--json]` | mide con un modelo local cuántas ediciones con una frase son válidas y correctas | 0 si ≥ 95 % válidas · 1 |
| `andromeda env themes\|list\|validate\|create\|inspect\|check\|export\|send\|restyle … [--json]` | los entornos sin abrir la app y sin modelo: monta un esquema (`create esquema.json --theme tech_slate`), mide cómo queda (`check <id>`), exporta (`export <id> --out x.pptx`) o lleva a otro entorno (`send <id> slides`) ([detalle](entornos-temas-y-exportacion.md)) | 0 · 1 error, o algo por corregir en `check` |
| `andromeda doctor vision [--json]` | qué complementos de documentos y visión están instalados y qué se usa sin ellos | 0 |
| `andromeda test fast\|parallel\|pr\|full\|explain\|doctor` | pruebas del código fuente ([detalle](graficos-y-pruebas.md#turbotest)) | 0 / 1 |
| `andromeda bench --model M [--runs 3]` | tok/s **medidos por Ollama local** (solo 127.0.0.1) | 0 / 3 |

Ejemplos:
```
andromeda run "añade tests a utils.py" --approval accept-edits --level high
andromeda run "resume el README" --approval never --json   # nada que pida permiso se ejecuta
andromeda plugin install ./catalogo/marketplace.json/notas && andromeda plugin authorize notas && andromeda plugin activate notas
andromeda audit verify
```

## Prueba de los entornos

```bash
andromeda studio env-test              # los siete entornos (medio minuto)
andromeda studio env-test sheet docs   # solo algunos
andromeda studio env-test --ui         # añade el recorrido en Chromium (Playwright)
andromeda studio env-test --json       # para scripts; sale con 0 si todo pasa
```

Se ejecuta desde el código fuente, con datos temporales y un motor simulado: no toca tus artefactos ni descarga modelos.
