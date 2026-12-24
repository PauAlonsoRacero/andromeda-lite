# Andromeda Code: el chat reparte el trabajo entre agentes

## Qué pasaba

Todo lo hacía un solo bucle, así que Code se comportaba como un chat. Además, en la app empaquetada 11 módulos buscaban `config/` donde no estaba y no se cargaba ningún agente. Y no había forma de confiar en una carpeta de Code: sus reglas, agentes, ganchos y ajustes nunca llegaban al modelo.

## Cómo funciona ahora

1. El chat principal lee la petición. Un saludo o una duda la responde él. Un encargo claro va a un agente. Uno con varias partes se divide en tareas con dependencias (`harness/orchestrator.py`).
2. Cada agente trabaja con contexto propio y las herramientas de su papel: Explorador, Investigador, Planificador, Programador y Revisor. Quien lee puede ir en paralelo; quien escribe va solo.
3. Con el trabajo hecho se comprueba: pasada de fallos sin modelo (`harness/bug_pass.py`), página en un navegador (`harness/page_gate.py`) y revisor que solo ve el diff. Lo que esté roto vuelve al Programador una vez.
4. El chat principal responde con los informes.

## Hilos

- Cada hilo tiene sus mensajes, archivos fijados, estado, cambios y Revisión. La Revisión está dentro del hilo y no en el chat normal.
- «En su propia carpeta» crea un worktree en `.andromeda-worktrees/<hilo>`, copia lo que pida `.worktreeinclude` y se quita solo si no hay cambios. No va dentro de `.andromeda/` porque esa carpeta está protegida contra escritura del agente.
- Tablero por estado (en cola, planificando, trabajando, por revisar, hecho) y de 1 a 4 hilos a la vez. En local, los que usan otro modelo esperan.
- Un clic devuelve la carpeta a como estaba antes de un turno.

## Permisos

| Modo | Qué hace sin preguntar |
|---|---|
| Preguntar | leer |
| Aceptar ediciones | leer y editar |
| Automático | leer, editar y comandos de riesgo bajo (consultas, pruebas, lint) si hay aislamiento completo sin red |
| Solo plan | leer |
| `dont-ask` (solo terminal y tareas programadas) | lo permitido; el resto se deniega |

Reglas por capas: las tuyas (`<datos>/settings.json`), `.andromeda/settings.json` y `.andromeda/settings.local.json`. Un `deny` de cualquier capa no lo levanta nadie. Un proyecto puede restringir por sí solo; para ampliar hace falta confiar en la carpeta y aprobar ese archivo, y si cambia se vuelve a pedir. El modo de permisos no sale nunca de un proyecto.

```json
{ "permissions": { "deny": ["delete"], "ask": ["run_command"], "allow": ["run_command(npm test)"] },
  "limits": { "max_rounds": 30 },
  "checks": { "after_edit": ["ruff check {file}"], "stop": "pytest -q" } }
```

`after_edit` corre tras cada edición. `stop` tiene que pasar para cerrar: si falla, el error vuelve al modelo y, si no lo arregla, la respuesta lo dice. Las reglas de `.andromeda/rules/*.md` con `paths` se cargan al tocar esos archivos (`src/**/*.py` incluye ahora `src/a.py`).

## Panel «Agentes»

- **Modelo de cada papel.** Planificar, explorar, programar y revisar. Solo lo elige la persona. En local hay un modelo cargado: cambiar de papel lo recarga.
- **Confío en esta carpeta.** Deja que lo que trae el proyecto llegue al agente. No concede permisos.
- **Preguntar antes de cambiar más de 3 archivos.** Apagado de serie. Solo cuenta en «Aceptar ediciones» y «Automático».
- **Abrir en un navegador las páginas que cambie.** Encendido si hay Chrome, Edge, Brave o Chromium.
- **Agentes del proyecto** (`.andromeda/agents/*.md`, 10 como mucho): los que solo leen valen; los que piden más esperan tu visto bueno.
- **Lo que recuerda de esta carpeta**, con opción de olvidar.

## Páginas en el navegador

Se abren a 1280×800 y 390×844. Se apuntan errores de JavaScript y consola, archivos que no cargan, página en blanco, desbordes e imágenes rotas, con dos capturas en Revisión. La página no sale a la red ni lee archivos ocultos o secretos. Un proyecto que se compila (JSX, TypeScript) solo se abre si el agente ha dejado su servidor en marcha.

Playwright no va dentro de la app empaquetada, así que se usa el navegador instalado con el mismo protocolo (CDP). Sin dependencias nuevas.

## API nueva

`/api/code/folders/{id}/` `review`, `review/findings/{id}`, `settings`, `settings/approve`, `trust`, `agents`, `agents/{nombre}/approve`, `memory`; `/api/code/threads/{id}` (`DELETE`), `review`, `worktree`, `files`; `/api/code/thread-settings`, `/api/code/agent-settings`, `/api/code/page-shots/{id}`. En `/api/agent/jobs`: `orchestrate`, `agents_review`, `agents_parallel`, `permission_mode: auto`.

## Límites

- El reparto depende del modelo: uno pequeño puede dividir peor. Si el plan no se entiende, el encargo va entero al Programador.
- La pasada de fallos solo caza lo evidente en lo añadido. No sustituye a las pruebas.
- Sin aislamiento completo, «Automático» pregunta los comandos igual que «Aceptar ediciones».
- Sin probar: modelos reales de Ollama, macOS y WKWebView, y Windows.
