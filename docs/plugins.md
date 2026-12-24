# Paquetes Andromeda (P8 · P66)

Un paquete es una carpeta con `andromeda-plugin.json` y, si los declara, `skills/`, `commands/`, `agents/` y `mcp.yaml`.
Los plugins de Claude (`.claude-plugin/plugin.json`) se leen con **soporte parcial explícito**: el validador lista qué
no funciona y por qué (hooks de Claude, agents/, LSP).

## Ciclo de vida — cuatro operaciones distintas, nada se autoactiva
| Operación | Qué hace | Qué NO hace |
|---|---|---|
| `andromeda plugin install <marketplace.json>/<nombre>` | valida, comprueba el sha256 del árbol y copia a `<datos>/packages/<nombre>/<versión>/` | no ejecuta código, no activa, no autoriza |
| `andromeda plugin authorize <nombre>` | acepta las capacidades de ESA versión y ese digest | — |
| `andromeda plugin activate <nombre> [--project id] [--off]` | activa global o por proyecto | — |
| `install` de una versión nueva | si amplía permisos o cambia el digest autorizado: **pendiente de revisión** con el diff; la anterior sigue activa | — |
| `andromeda plugin review <n> --accept/--reject` · `rollback <n>` | aceptar (y volver a autorizar) o volver a la anterior | — |

Componentes con espacio de nombres `paquete:componente`; si dos paquetes activos exponen el mismo nombre corto se
informa la colisión (`PackageStore.components()`), ninguno gana en silencio.
El CLI trabaja sin red: solo instala `source.type=path`; git/url se rechazan con un mensaje claro.

## Ejemplo completo
```
notas/
  andromeda-plugin.json
  skills/resumir/SKILL.md
  mcp.yaml
```
```json
{"name": "notas", "version": "1.0.0", "description": "Resúmenes y notas de reunión", "author": "Pau", "license": "MIT",
 "requires": {"andromeda_min": "1.2.0", "ollama_min": "0.12.0"},
 "permissions": {"sandbox": "workspace", "network": "off", "tools": ["read_file", "write_file"]},
 "components": {"skills": ["resumir"], "mcp": "mcp.yaml",
                "hooks": [{"event": "pre_tool", "type": "command", "command": "python3 check.py"}]}}
```
`mcp.yaml`: `servers: {notas-fs: {command: npx, args: ["-y", "@modelcontextprotocol/server-filesystem@2025.8.21", "."]}}`
(versión exacta obligatoria). Los hooks de paquete solo son de tipo `command`, eventos ('pre_tool', 'post_tool', 'post_turn'), corren con
`andromeda_plugin_hooks` (apagado por defecto), 5 s, sin secretos, y solo pueden **restringir**.

Validación: `andromeda plugin validate <carpeta>` — esquema, nombres, lint estricto de cada skill (tokens), tipos de hook,
conectores con versión fijada, sin symlinks, ≤ 500 archivos / 20 MB.

## Catálogo (`marketplace.json`)
```json
{"packages": [{"name": "notas", "version": "1.0.0", "source": {"type": "path", "ref": "notas"},
               "sha256": "<digest del árbol: python -c 'from app.packages import digest; print(digest(\"notas\"))'>",
               "risk": "normal", "summary": "Resúmenes y notas de reunión"}]}
```

## JSON Schema — andromeda-plugin.json
```json
{
 "$schema": "https://json-schema.org/draft/2020-12/schema",
 "title": "andromeda-plugin.json",
 "type": "object",
 "required": [
  "name",
  "version",
  "description"
 ],
 "properties": {
  "name": {
   "type": "string",
   "pattern": "^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$"
  },
  "version": {
   "type": "string",
   "pattern": "^\\d+\\.\\d+\\.\\d+(?:[-+][0-9A-Za-z.-]+)?$"
  },
  "description": {
   "type": "string",
   "maxLength": 1024
  },
  "author": {
   "type": "string"
  },
  "license": {
   "type": "string"
  },
  "requires": {
   "type": "object",
   "properties": {
    "andromeda_min": {
     "type": "string"
    },
    "ollama_min": {
     "type": "string"
    }
   }
  },
  "permissions": {
   "type": "object",
   "properties": {
    "sandbox": {
     "enum": [
      "none",
      "workspace",
      "strict"
     ]
    },
    "network": {
     "enum": [
      "off",
      "ask",
      "allowlist"
     ]
    },
    "domains": {
     "type": "array",
     "items": {
      "type": "string"
     }
    },
    "tools": {
     "type": "array",
     "items": {
      "type": "string"
     }
    }
   }
  },
  "components": {
   "type": "object",
   "properties": {
    "skills": {
     "type": "array",
     "items": {
      "type": "string"
     }
    },
    "commands": {
     "type": "array",
     "items": {
      "type": "string"
     }
    },
    "agents": {
     "type": "array",
     "items": {
      "type": "string"
     }
    },
    "mcp": {
     "type": "string"
    },
    "hooks": {
     "type": "array",
     "items": {
      "type": "object"
     }
    }
   }
  },
  "userConfig": {
   "type": "object"
  }
 }
}
```

## JSON Schema — marketplace.json
```json
{
 "$schema": "https://json-schema.org/draft/2020-12/schema",
 "title": "marketplace.json",
 "type": "object",
 "required": [
  "packages"
 ],
 "properties": {
  "packages": {
   "type": "array",
   "items": {
    "type": "object",
    "required": [
     "name",
     "source",
     "sha256",
     "risk",
     "summary"
    ],
    "properties": {
     "name": {
      "type": "string"
     },
     "version": {
      "type": "string"
     },
     "source": {
      "type": "object",
      "required": [
       "type"
      ],
      "properties": {
       "type": {
        "enum": [
         "git",
         "path",
         "url"
        ]
       },
       "ref": {
        "type": "string"
       }
      }
     },
     "sha256": {
      "type": "string",
      "pattern": "^[0-9a-f]{64}$"
     },
     "risk": {
      "enum": [
       "normal",
       "high"
      ]
     },
     "summary": {
      "type": "string",
      "maxLength": 300
     }
    }
   }
  }
 }
}
```

## Cambios mínimos para cargar paquetes activos
- skills: `SkillRegistry.set_extra_dirs()` recibe `<datos>/packages/<n>/<v>/skills` de los activos (ya existe para plugins).
- MCP: los conectores del paquete pasan por `mcp/imported` (pendientes, con huella) — nunca se arrancan al instalar.
