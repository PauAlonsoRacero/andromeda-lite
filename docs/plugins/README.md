# Plugins, skills e importadores — formatos y flujos

Guía técnica para quien crea o importa extensiones de Andromeda Lite. Todo lo que aquí se muestra está en `docs/plugins/ejemplos/` y **pasa el validador** (`tests/test_v10_doc03_plugins.py` lo comprueba en cada ejecución). La referencia completa de esquemas JSON está en [docs/plugins.md](../plugins.md).

## 1. Qué es cada cosa
| Pieza | Qué es | Dónde vive |
|---|---|---|
| **Skill** | Una carpeta con `SKILL.md`: instrucciones que el modelo carga cuando la descripción encaja con lo que pides. | `skills/<nombre>/SKILL.md` |
| **Paquete (plugin)** | Una carpeta con `andromeda-plugin.json` que agrupa skills, comandos, un `mcp.yaml` de conectores y, opcionalmente, hooks. | `<datos>/packages/<nombre>/<versión>/` al instalarlo |
| **Plugin de Claude** | Una carpeta con `.claude-plugin/plugin.json`. Se lee con **soporte parcial explícito** (sección 5). | igual que un paquete |
| **Catálogo** | `marketplace.json`: lista de paquetes con su huella SHA-256. | donde lo tengas |
| **Importador** | `andromeda import claude|codex|gemini|cursor`: trae instrucciones, y si lo pides skills y conectores, de otra herramienta instalada **en tu equipo**. | CLI |

## 2. Formatos

### 2.1 `SKILL.md`
```markdown
---
name: resumir                 # = nombre de la carpeta; minúsculas, números y guiones; sin «anthropic» ni «claude»
description: 'Resume notas de reunión … Úsala cuando …'   # qué hace y CUÁNDO usarla; en tercera persona; ≤ 1024
license: MIT
---
Cuerpo con el procedimiento (≤ 500 líneas y ~1.200 tokens).
```
Ejemplo completo: [`ejemplos/notas/skills/resumir/SKILL.md`](ejemplos/notas/skills/resumir/SKILL.md). Las skills **integradas** además exigen las secciones «Cuándo no usarla», «Formato de salida» y «Verificación» y declarar licencia; las de terceros no están obligadas, pero el ejemplo las lleva porque con modelos locales funcionan mejor.

### 2.2 `andromeda-plugin.json`
Campos obligatorios: `name` (`^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$`), `version` (semver `x.y.z`) y `description`. Opcionales: `author`, `license`, `requires`, `permissions` (`sandbox`: none/workspace/strict; `network`: off/ask/allowlist, con `domains` si es allowlist; `tools`), `components` (`skills`, `commands`, `agents`, `mcp`, `hooks`) y `userConfig`.
Ejemplo: [`ejemplos/notas/andromeda-plugin.json`](ejemplos/notas/andromeda-plugin.json).

### 2.3 `mcp.yaml` (conectores del paquete)
Cada servidor es un comando local (`command` + `args`). `npx`/`uvx` exigen **versión exacta** (`paquete@1.2.3`, `paquete==1.2.3`): sin versión fijada el validador lo rechaza. Ejemplo: [`ejemplos/notas/mcp.yaml`](ejemplos/notas/mcp.yaml).

### 2.4 `marketplace.json`
`{"packages": [{name, version, source: {type: "path", ref}, sha256, risk, summary}]}`. El `sha256` es la huella del árbol de la carpeta (`app.packages.digest`). Solo se instala `source.type=path`; git y URL se rechazan con un mensaje claro. Ejemplo: [`ejemplos/marketplace.json`](ejemplos/marketplace.json).

## 3. Validar e instalar
```bash
andromeda plugin validate docs/plugins/ejemplos/notas     # esquema, nombres, lint estricto de cada skill, hooks, conectores fijados, límites
andromeda plugin install docs/plugins/ejemplos/marketplace.json/notas   # muestra lo que pide y, al confirmar (o con `--yes` sin terminal), comprueba la huella y copia; NO ejecuta ni activa nada
andromeda plugin authorize notas                          # aceptas las capacidades de ESA versión
andromeda plugin activate notas                           # global, o --project <id>
```
El validador rechaza, entre otras cosas: nombre o versión inválidos, `permissions.tools` o `domains` con `*`, `network: allowlist` sin dominios, hooks de tipos o eventos no permitidos, skills declaradas sin `SKILL.md`, conectores `npx`/`uvx` sin versión exacta, enlaces simbólicos y paquetes de más de 500 archivos o 20 MB.

## 4. Qué se importa y qué no
`andromeda import <herramienta>` lee **solo archivos de tu equipo** (la carpeta indicada con `--path` y tu carpeta personal). No se conecta a ninguna cuenta.
| Herramienta | Instrucciones | Skills (`--skills`) | Conectores (`--mcp`) |
|---|---|---|---|
| claude | `CLAUDE.md`, `~/.claude/CLAUDE.md` | `.claude/skills`, `~/.claude/skills` | `.mcp.json` |
| codex | `AGENTS.md`, `~/.codex/AGENTS.md` | no | `~/.codex/config.toml` |
| gemini | `GEMINI.md`, `~/.gemini/GEMINI.md` | no | `~/.gemini/settings.json` |
| cursor | `.cursorrules`, `.cursor/rules/*` | no | `.cursor/mcp.json` |
- Las instrucciones se recortan a 20 000 caracteres. Las skills pasan por el validador y **los scripts que traigan no se activan**. Los conectores entran **desactivados**: solo se activan tras aprobar el comando exacto (huella SHA-256 del comando mostrado), y los **valores** de variables de entorno no se copian, solo sus nombres (la clave la escribes tú en Andromeda).
- **No se importa:** hooks de otras herramientas, agentes, servidores LSP, historial de chats, cuentas, claves ni sesiones. Un conector remoto que pida iniciar sesión (OAuth) lo configuras tú; Andromeda no promete acceso a cuentas externas ni lo gestiona.
Prueba el plan sin escribir nada con `--dry-run`.

## 5. Plugins con formato de Claude (soporte parcial)
Se aceptan `.claude-plugin/plugin.json` y sus `skills/`. Se **ignoran y se listan como no compatibles**: `hooks`, `agents/` y servidores LSP. Ejemplo: [`ejemplos/estilo-claude`](ejemplos/estilo-claude).

## 6. Modelo de seguridad
1. **Instalar no es ejecutar ni autorizar ni activar:** son cuatro operaciones distintas y nada se autoactiva.
2. **Huella:** el árbol completo se resume en un SHA-256; una versión nueva que cambie el digest autorizado o amplíe permisos queda **pendiente de revisión** con el diff, y la anterior sigue activa (`review --accept|--reject`, `rollback`).
3. **Permisos mínimos y explícitos:** lo que el paquete pide (herramientas, red, sandbox) se muestra antes de autorizar; pedir ejecutar sin sandbox es riesgo alto con aviso.
4. **Conectores:** versión exacta obligatoria; comandos con intérpretes o utilidades peligrosas (`curl`, `bash`, `rm`…) se marcan; claves en el almacén del sistema, nunca en la línea de comandos.
5. **Hooks:** solo de tipo `command`, eventos `pre_tool`/`post_tool`/`post_turn`, apagados por defecto (`andromeda_plugin_hooks`), 5 s, sin secretos y solo pueden **restringir**.
6. **Contenido no fiable:** las skills y paquetes de terceros son texto que el modelo leerá; el lint avisa de lo ambiguo pero **no demuestra que unas instrucciones sean inocuas**. Léelas antes de autorizar.
7. **Límites reales:** el sandbox no equivale a aislamiento de nivel de sistema operativo; ver [SECURITY.md](../../SECURITY.md).

## 7. Cómo se prueba esta guía
`tests/test_v10_doc03_plugins.py`: los ejemplos pasan `validate_package`, el catálogo pasa `validate_catalog` con la huella correcta, `install` por CLI funciona y variantes rotas de cada ejemplo **fallan** por la razón que la guía dice. No se probó con plugins de terceros reales descargados de internet.
