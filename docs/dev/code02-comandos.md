# CODE-02 — Comandos `/`, menciones `@`, cola y atajos

## Catálogo (`GET /api/commands/catalog`)
Una sola lista para el compositor de Chat y de Code. Fuentes: **integrados**, **skills** (se invocan con `/nombre`) y **prompts MCP**.
Prompts MCP: **no soportados todavía** (el cliente MCP no implementa `prompts/list`); la respuesta lo dice (`mcp_prompts.supported = false`).
Una skill que se llame como un comando integrado no lo tapa.

## Comandos integrados
| Comando | Alias | Tipo | Qué hace |
|---|---|---|---|
| `/clear` | `/limpiar` | acción | Empieza una conversación nueva; la actual se conserva. |
| `/commit` | — | prompt | Redacta un mensaje de commit para unos cambios. |
| `/debug` | `/depura` | prompt | Diagnostica un error de forma sistemática. |
| `/explain` | `/explica` | prompt | Explica un concepto desde cero, con un ejemplo concreto. |
| `/help` | `/ayuda` | acción | Lista todos los comandos disponibles. |
| `/improve` | `/mejora` | prompt | Mejora la redacción de un texto. |
| `/plan` | — | acción | Abre o cierra el panel de progreso del agente. |
| `/refactor` | `/refactoriza` | prompt | Reestructura código sin cambiar su comportamiento. |
| `/review` | `/revisa` | prompt | Revisa código en busca de bugs, seguridad y estilo. |
| `/skills` | — | acción | Muestra las skills disponibles. |
| `/sql` | — | prompt | Escribe u optimiza una consulta SQL. |
| `/summarize` | `/resume` | prompt | Resume un texto largo en sus puntos clave. |
| `/test` | `/tests` | prompt | Escribe tests para el código dado. |
| `/translate` | `/traduce` | prompt | Traduce un texto conservando el tono. |
| `/code-review` | — | acción | Revisa los cambios de git en solo lectura y propone arreglos con evidencia. |
| `/goal` | — | acción | Fija una meta: el agente sigue hasta cumplirla o agotar el tope. Uso: /goal <condición>. |
| `/run` | — | acción | Arranca el proyecto con su receta aprobada (sigue pidiendo tu aprobación por comando). |
| `/security-review` | — | acción | Revisa la seguridad de los cambios de git (solo lectura). |
| `/simplify` | — | acción | Busca simplificaciones en los cambios de git (solo lectura). |
| `/verify` | — | acción | Verifica el proyecto con su receta aprobada (sigue pidiendo tu aprobación por comando). |

Aparte, `/imagen` (`/image`) lo trata el propio chat para generar imágenes; no pasa por este catálogo.

Los comandos de tipo *prompt* necesitan argumentos (`/review <código>`); sin ellos no se expanden (el usuario aún escribe). Las *acciones* las ejecuta la interfaz y **nunca llegan al modelo**.

## Regla de seguridad
Un comando solo reescribe el texto que ve el modelo. No cambia herramientas, modo ni permisos: lo que el agente haga después pasa por el mismo motor de permisos que si el usuario hubiera escrito la instrucción a mano. Los permisos se calculan con lo que el usuario **escribió**, no con el texto expandido (en `routes/agent.py` la expansión va después de `set_user_messages`).

## Antes / ahora
- Antes: `/clear`, `/skills` y `/help` figuraban en la lista pero **se enviaban al modelo como texto**; en el agente (Code) ningún `/comando` ni `/skill` se expandía.
- Ahora: las acciones se ejecutan en la interfaz y el agente expande comandos y skills.

## Menciones `@` (solo Code)
Al escribir `@` y parte de un nombre, el compositor ofrece archivos de la carpeta de trabajo (`/api/code/folders/{id}/fs/search`, que ya omite `node_modules`, `.git`, etc.). Elegir uno inserta `@ruta/relativa` **como texto**: mencionar no lee ni concede nada; si el agente quiere leerlo usa la herramienta de lectura, con su permiso.

## Cola y atajos
Mientras el modelo responde, Enter pone el mensaje en cola (máx. 5, visibles y quitables) y salen en orden. Paleta: `↑↓` mover, `Enter`/`Tab` elegir, `Esc` cerrar. Lista accesible (`combobox` + `listbox`).
