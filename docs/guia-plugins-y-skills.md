# Guía de plugins y skills de Andromeda

Un **plugin** es un paquete de skills (más comandos y conectores recomendados). Una **skill** es una carpeta con un `SKILL.md`: instrucciones que el modelo carga solo cuando la tarea encaja. Esta guía define el formato; el validador lo comprueba sin ejecutar nada:

```
python -m app.skills validate <carpeta-de-la-skill>
python -m app.skills validate-plugin <carpeta-del-plugin>
```

## Estructura de carpetas

```
mi-plugin/
├── plugin.yaml            # manifiesto (formato Andromeda)
├── README.md              # opcional: se muestra en la ficha
└── skills/
    └── mi-skill/
        ├── SKILL.md       # obligatorio
        ├── references/    # detalle que el cuerpo enlaza (un solo nivel)
        ├── scripts/       # opcional; NO se ejecutan solos
        └── assets/
```

El formato de plugin de Claude (`.claude-plugin/plugin.json`, `skills/`, `commands/`, `agents/`, `hooks/`, `.mcp.json`) también se lee tal cual; ver el informe de compatibilidad (ECO-07).

## `plugin.yaml`

| Campo | Obligatorio | Regla |
|---|---|---|
| `id` | sí | minúsculas, números y guiones; **igual al nombre de la carpeta** |
| `name`, `description` | recomendados | `description` ≤ 1024 caracteres |
| `category`, `version` | no | `version` con forma `X.Y.Z` (aviso si no) |
| `modes` | no | subconjunto de `[chat, code]`; sin el campo, ambos |
| `connectors` | no | ids de `config/mcp_servers.yaml`; se **recomiendan**, nunca se activan solos |
| `cli` | no | perfiles de `config/cli_profiles` |
| `default_enabled` | no | `true`/`false` |
| `runtimes` | no | `python`, `node`, `shell` o `none`: qué necesitan los scripts de sus skills |
| `license` | no | licencia SPDX (`MIT`, `Apache-2.0`…) |
| `origin` | no | URL https de origen o `local` |
| `requires` | no | `{tools: [...], connectors: [...]}` que deben existir |
| `strict` | no | `true` = modo estricto (1.2): o cumple entero o no se carga |
| `permissions` | con `strict` | `{read, write, network, commands}`, exactamente lo que necesita |
| `smoke_test` | con `strict` | lista de pruebas de que funciona |
| `retired` | no | `true` = no se ofrece; quien lo tenga activo lo conserva |

Sin `strict`, las claves desconocidas dan un aviso, no un error: los plugins existentes siguen cargando.

### Modo estricto (1.2)

Los 17 plugins propios que se ofrecen llevan `strict: true`. En ese modo:

- **Permisos exactos.** `network` son los hosts de sus conectores remotos, `commands` los programas de sus perfiles `cli`, y `read`/`write`
  lo que declaran los scripts de sus skills. Si falta algo o sobra algo, falla. No se admiten `*`, `**`, rutas absolutas ni shells.
- **`requires.tools`** solo nombra herramientas que existen.
- **`smoke_test`** lleva al menos una prueba: `{document: docx|xlsx|pptx}` genera un archivo con el generador real y lo vuelve a abrir;
  `{activates: <skill>, prompt: "…"}` comprueba que el selector real elige esa skill, entre las del plugin.
- La prueba se pasa al activar el plugin. Si falla, la API responde 422 (`err.plugin_smoke`) y el plugin sigue apagado. Un programa que no
  está instalado se marca como omitido y no la hace fallar. A mano: `andromeda plugin smoke [<id>]`.

`permissions` describe y limita lo que el plugin aporta; no concede nada: conectores, órdenes y escritura siguen pidiendo su aprobación.

### `.mcp.json` sin firma: bloqueado (1.2)

| Plugin | Se ofrecen sus conectores si… |
|---|---|
| Incluido con Andromeda | su `.mcp.json` coincide con `config/plugins/claude-mcp.lock.json` |
| Instalado por ti | lleva `andromeda-plugin.json` con firma válida de un editor que tienes en tu almacén de confianza |

En los demás casos salen como «Bloqueado» en la ficha (`blocked_connectors`, `mcp_status`, `mcp_reason`). Puedes añadir el conector a mano en
Conectores, con su revisión de siempre. Tras actualizar los plugins incluidos y revisar los cambios: `python scripts/lock_claude_mcp.py`.

### Plugins retirados (1.2)

`creador`, `datos-y-negocio`, `documentacion-corporativa`, `formacion-y-capacitacion`, `oficina-de-proyectos` y `operaciones-it` solo aportaban
texto: ni conectores, ni perfiles CLI, ni más herramientas que leer, buscar y escribir. Llevan `retired: true`. Sus archivos siguen en el árbol
y siguen funcionando para quien los tenga activos; para recuperar uno, quita esa línea.

**Skills con gate dentro de un plugin (01-dic).** Si el plugin trae `skills/gate.json` (aunque sea `{}`), activar el plugin no basta:
cada skill sigue pendiente (solo con `/nombre`) hasta que un gate NEW-112 con modelo real aprobado para ESE `SKILL.md` se registre
ahí: `python -m eval.skills_gate --skill <id> --plugin <plugin> --reader ollama --model <modelo> --record`. Lo usan
`sysadmin-ciberseguridad`, `mlops-datos` y los plugins de empresa de abajo; su procedencia está en `PROCEDENCIA.json` y `NOTICE.md` del plugin.

```yaml
id: informes
name: Informes
description: Informes breves con citas.
version: 1.0.0
modes: [chat, code]
connectors: []
runtimes: [python]
license: MIT
origin: local
```

## `SKILL.md`

Frontmatter YAML + cuerpo en Markdown (estándar abierto Agent Skills).

| Campo | Regla |
|---|---|
| `name` | obligatorio, 1–64, minúsculas/números/guiones, igual a la carpeta |
| `description` | obligatoria, ≤ 1024: **qué hace y cuándo usarla**, en tercera persona |
| `license` | las skills integradas la declaran |
| `compatibility` | opcional, ≤ 500 |
| `metadata` | mapa texto→texto; propios: `andromeda-triggers`, `andromeda-specialists`, `andromeda-modes`, `andromeda-auto: "false"` |
| `allowed-tools` | opcional y **solo informativo**: una skill nunca amplía permisos |

Las skills integradas siguen además la plantilla ECO-01: secciones `## Cuándo no usarla`, `## Formato de salida` y `## Verificación`.

**Niveles por modelo y potencia (15-dic, `backend/app/skills/depth.py`).** Dos secciones opcionales cambian lo que entra al activarse:
`## Versión compacta` sustituye al procedimiento y al ejemplo con modelos pequeños (≤ 8 B declarados en el nombre) o con potencia
«Rápido»; `## Ampliación` solo entra con modelos grandes (> 20 B) o con potencia «Máximo». La potencia baja o sube un nivel
(Rápido −1, Máximo +1; Equilibrado y Fuerte no cambian). Las secciones de plantilla se conservan siempre. Sin estas secciones, la
skill entra igual que antes. El linter mide la variante más larga (la compacta y la completa nunca entran juntas).

### Estándar completo L1/L2/L3 (1.2)

Una skill entra en el estándar en cuanto declara `non_triggers`, `required_tools` o `permissions`. Las demás siguen igual.

| Nivel | Qué lleva | Cuándo se lee |
|---|---|---|
| L1 | `name`, `description`, `triggers`, `non_triggers`, `required_tools`, `permissions` | siempre: decide si se activa |
| L2 | `SKILL.md` de ≤ 300 líneas, con pasos numerados y `## Recuperación de errores` (tabla fallo, diagnóstico, arreglo) | al activarse |
| L3 | `references/` sin subcarpetas y `scripts/` ejecutables | bajo demanda |

```yaml
triggers:                       # frases reales con las que se pide
  - archivo word fichero word
scope: env:slides                # opcional: solo se ofrece en ese entorno (env:docs, env:slides, env:sheets, env:canva, env:board, env:data, env:code). Sin él, global
non_triggers:                   # la descartan si TODAS sus palabras con contenido están en el mensaje (mínimo dos)
  - extrae el texto del docx
required_tools: [create_document]
permissions:                    # lo que pueden tocar sus scripts
  read: ['**/*.docx', '**/*.json']
  write: []
  network: []                   # siempre vacío si hay scripts: corren sin red
  commands: []
```

- `non_triggers` solo afecta a la activación automática: `/nombre` funciona siempre. Evita verbos que también sirvan para pedir la skill:
  «resume el docx» bloquearía «genera un docx con el resumen».
- **Scripts.** El modelo los llama con `skill_script` y les pasa `inputs` (archivos del proyecto que encajen con `permissions.read`) o `text`.
  Corren sobre una copia temporal de la skill, con aislamiento y sin red. Convenio de salida: 0 bien, 1 hay problemas, 2 no se pudo leer.
- **`evals/cases.json`**: de 2 a 5 casos positivos con `assertions` y al menos uno negativo. Tipos: `contains`, `not_contains`, `regex`,
  `max_chars`, `json` y `script` (la respuesta pasa por un script de la skill y tiene que salir con 0).
- **Linter**: `andromeda skill lint <skill> --forge`. Mira además secretos, instrucciones ocultas, exfiltración, ejecución remota y permisos
  comodín. Es lo que se puede comprobar leyendo del OWASP Agentic Skills Top 10; no demuestra que una skill ajena sea inocua.
- **Solapes**: `andromeda skill overlap [<skill|carpeta>] [--semantic <modelo de embeddings>]`. Dos skills casi iguales son un error, salvo
  que una remita a la otra por su nombre.
- **Sello «verified»**: `andromeda skill ablate <skill> --model <modelo>` compara cada caso con y sin la skill. Se concede solo con un modelo real,
  activación perfecta, más aciertos que sin ella, ningún caso peor y al menos la mitad bien. Va ligado al contenido: si cambia un archivo, se
  pierde. Con tan pocos casos solo dice que ayuda en ellos con ese modelo. En el Mac: `evaluar-skills.command`.

## Mensajes del validador

Cada error dice el archivo, el campo y cómo arreglarlo, p. ej. `plugin.yaml: [id] «x» debe coincidir con el nombre de la carpeta «y»`. Un plugin con una skill inválida indica cuál (`skills/<nombre>: …`).

## Plugins de empresa (01-dic, ronda 3)

Andromeda se orienta a un entorno profesional: las skills piden aprobación y responsable, dejan evidencias para auditoría, marcan los
supuestos y trabajan en local (los documentos de la organización no salen del equipo). Todos los plugins vienen **desactivados**, sin
conectores ni CLI, con `skills/gate.json` (cada skill sigue pendiente hasta su gate NEW-112 con modelo real; mientras tanto, con `/nombre`).

| Plugin | Perfil de empresa | Skills |
|---|---|---|
| `gobierno-it-y-cumplimiento` | seguridad de la información, cumplimiento, auditoría | `sgsi-iso27001`, `nis2-preparacion`, `analisis-de-riesgos`, `auditoria-interna`, `gestion-de-proveedores`, `rgpd-lopdgdd`, `ens-cumplimiento` |
| `operaciones-it` | service desk y operaciones (ITIL) | `gestion-de-incidencias`, `gestion-de-cambios-cab`, `postmortem-sin-culpables`, `acuerdos-de-servicio-sla`, `continuidad-y-dr` |
| `oficina-de-proyectos` | PMO y dirección de proyectos | `acta-de-constitucion-proyecto`, `informe-de-estado-a-direccion`, `registro-de-riesgos-proyecto` (más `plan-de-proyecto`, en `adaptadas/`) |
| `documentacion-corporativa` | documentación y comunicación de empresa | `procedimiento-normalizado-sop`, `politica-corporativa`, `acta-formal-de-reunion`, `informe-ejecutivo`, `informe-tecnico-de-implantacion`, `propuesta-comercial`, `respuesta-a-licitacion`, `escritura-es-ca` |
| `datos-y-negocio` | gestión, control de gestión y finanzas | `definicion-de-kpis`, `informe-de-negocio`, `analisis-financiero-basico`, `forecast-y-presupuesto` |
| `formacion-y-capacitacion` | RR. HH. y responsables de equipo | `evaluacion-de-competencias`, `onboarding-de-empleados` |
| `sysadmin-ciberseguridad` | sistemas y seguridad operativa | las 6 de siempre más `entorno-de-preproduccion` |
| `mlops-datos` | datos, IA y MLOps | las 5 de siempre, con entornos dev/pre/pro y aprobación |

**Renombrados y reubicados.** El plugin `estudio-asir` se retiró (movido a `_to_delete/estudio-asir-01dic/`): `simulacro-de-examen` →
`evaluacion-de-competencias`; `memoria-de-practicas` → `informe-tecnico-de-implantacion`; `practica-de-laboratorio` →
`entorno-de-preproduccion` (plugin `sysadmin-ciberseguridad`); `escritura-es-ca` pasa a `documentacion-corporativa` con tono corporativo.
`rgpd-lopdgdd` y `ens-cumplimiento` pasan de `sysadmin-ciberseguridad` a `gobierno-it-y-cumplimiento`. Si alguien tenía activo
`estudio-asir`, debe activar el plugin que corresponda.

## Métodos de trabajo (15-dic, ronda 4)

Plugin `metodos-de-trabajo`, desactivado por defecto, sin conectores ni CLI y con `skills/gate.json`. Siete skills **propias** (texto
escrito para Andromeda) inspiradas en skills públicas de Anthropic (Apache-2.0), con niveles compacto / estándar / completo:
`desarrollo-de-funcionalidad`, `simplificar-codigo`, `probar-app-web`, `instrucciones-del-proyecto`, `coescribir-documento`,
`trabajar-con-pdf` y `demostracion-matematica`. La inspiración se cita en `metadata.andromeda-inspiration` y en el `NOTICE.md` del plugin.

## Skills de repositorios de GitHub (15-dic, ronda 5)

Diez skills de repositorios públicos con licencia MIT, **reescritas** para Andromeda (no son copias): viven en `config/skills/adaptadas/`, quedan pendientes hasta un gate con modelo real (solo «/nombre» mientras tanto) y llevan `upstream-repo`, `upstream-path`, `upstream-commit` (40 hex), `upstream-license` y `upstream-author`. La atribución y el texto MIT están en `config/skills/adaptadas/NOTICE.md`.

| Skill | Origen | Qué aporta en Andromeda |
|---|---|---|
| `auditoria-de-seguridad-verificada` | cloudflare/security-audit-skill | Cada hallazgo se reproduce con `run_command` en el sandbox o se descarta; sin red. |
| `interrogar-un-plan` | mattpocock/skills (grilling) | Preguntas por rondas con respuesta recomendada; deja el plan acordado con `update_plan`. |
| `escribir-para-agentes` | mattpocock/skills (writing-for-agents) | Prompts, ANDROMEDA.md y descripciones de skill pensadas para el router léxico. |
| `mejorar-arquitectura-del-codigo` | mattpocock/skills (improve-codebase-architecture) | Módulos profundos e interfaces pequeñas, con `find_symbol`/`read_symbol`. |
| `revision-adversarial` | addyosmani/agent-skills (doubt-driven-development) | Segunda lectura que intenta romper la conclusión antes de darla por buena. |
| `accesibilidad-web` | addyosmani/agent-skills (accessibility-engineering) | WCAG 2.2 AA con comprobaciones reproducibles (teclado, contraste, etiquetas). |
| `retirada-y-migracion` | addyosmani/agent-skills (deprecation-and-migration) | Retirar APIs o funciones con expandir-migrar-contraer y tablas sin parada. |
| `instrumentar-observabilidad` | addyosmani/agent-skills (observability-and-instrumentation) | Logs estructurados, métricas y trazas sin datos personales ni secretos. |
| `modo-conciso` | juliusbrussee/caveman | Respuestas cortas que ahorran tokens sin perder precisión técnica. |
| `naturalizar-texto` | blader/humanizer | Quita los patrones de texto «generado» sin inventar datos. |

Todas tienen `## Versión compacta` y `## Ampliación` (niveles por modelo y potencia), suites de activación y calidad en `eval/skills/<id>/` con la validación congelada, y `andromeda-network: none`. Descartados: multica-ai/andrej-karpathy-skills (sin licencia), tt-a1i/archify (depende de diagramas mermaid que la interfaz no pinta), el tutor socrático de janestreet y las skills de handoff/context-engineering (se solapan con skills que ya existen).

## Skills con recursos a partir de repositorios de referencia (15-dic, ronda 6)

Doce skills que replican la estructura de las skills de referencia (anthropics/skills, mattpocock/skills, addyosmani/agent-skills,
huggingface/skills): un `SKILL.md` corto con el método y una carpeta `references/` con el detalle (plantillas, formatos, listas de
comprobación), que el modelo lee bajo demanda con `skill_resource` (cada recurso ≤ 2.000 tokens, citado en el cuerpo).

- Plugin **Diseño y comunicación** (`diseno-y-comunicacion`, apagado, propias inspiradas en anthropics/skills, Apache-2.0):
  `direccion-visual`, `temas-visuales` (diez temas propios), `arte-generativo` (canvas con semilla, sin librerías),
  `comunicacion-interna` (3P, boletín, preguntas frecuentes) y `segunda-mirada` (preguntas para revisar antes de decidir).
- Plugin **Ingeniería de producto** (`ingenieria-de-producto`, apagado, adaptadas MIT): `modelado-de-dominio`, `cortes-verticales`,
  `triaje-de-issues`, `prototipo-desechable` (mattpocock/skills), `entrega-incremental` y `contrato-de-calidad` (addyosmani/agent-skills).
- `estimar-memoria-de-modelo` en **Métodos de trabajo** (inspirada en huggingface/skills hf-mem, Apache-2.0): pesos + caché KV + margen
  con los metadatos locales de Ollama; una medición propia manda sobre la fórmula.

Todas quedan pendientes de gate (solo «/nombre»). Desde esta ronda, una skill que la persona lanza con «/nombre» puede leer sus
propios `references/` aunque el modelo no pueda lanzarla solo (antes quedaban inalcanzables hasta el gate).
`awesome-openclaw-skills` es solo un índice de enlaces con licencias desconocidas: se usó como referencia de temas, no como fuente.
