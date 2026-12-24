# Catálogo de skills integradas (ECO-01)

Generado por `scripts/skills_catalog.py`; no editar a mano. Procedencia en `config/skills/PROCEDENCIA.json`.

| Skill | Origen | Licencia | Casos de evaluación | Plantilla | Ejecutable | SHA-256 |
|---|---|---|---|---|---|---|
| `api-design` | andromeda | MIT | 3 | sí | no | `d6ffc237fcf0` |
| `aprendizaje-guiado` | andromeda | MIT | 3 | sí | no | `32981fdd9796` |
| `code-review` | andromeda | MIT | 3 | sí | sí | `1121a6c47a38` |
| `crear-docx` | andromeda | MIT | 3 | sí | sí | `dcf761ef323c` |
| `crear-pagina-web` | andromeda | MIT | 3 | sí | no | `84c1883fc8c3` |
| `crear-pptx` | andromeda | MIT | 3 | sí | sí | `197e6b649d43` |
| `crear-skill` | andromeda | MIT | 3 | sí | no | `9790177e72fe` |
| `crear-xlsx` | andromeda | MIT | 3 | sí | sí | `294632061d37` |
| `data-analysis` | andromeda | MIT | 3 | sí | sí | `da285b31502e` |
| `debugging` | andromeda | MIT | 3 | sí | sí | `31b04f04668a` |
| `flashcards-y-test` | andromeda | MIT | 3 | sí | no | `0da905c3710f` |
| `graficos-en-la-respuesta` | andromeda | MIT | 3 | sí | no | `f7631abb297b` |
| `incident-response` | andromeda | MIT | 3 | sí | no | `53b11842745b` |
| `informe-breve-con-citas` | andromeda | MIT | 3 | sí | no | `49e946fcb497` |
| `investigacion-profunda` | andromeda | MIT | 3 | sí | no | `cd5eb723467c` |
| `investigacion-profunda-local` | andromeda | MIT | 3 | sí | no | `7c80bead9c1e` |
| `learning` | andromeda | MIT | 3 | sí | no | `f87185188c69` |
| `plan-de-estudio` | andromeda | MIT | 3 | sí | no | `2a5a444099c9` |
| `redaccion-de-correo` | andromeda | MIT | 3 | sí | no | `9f3d41710521` |
| `refactoring` | andromeda | MIT | 3 | sí | no | `4e5435e3494b` |
| `resumen-de-documento` | andromeda | MIT | 3 | sí | no | `224f2d111dac` |
| `revision-seguridad-agente` | andromeda | MIT | 3 | sí | no | `77b361f6aeab` |
| `sql-optimization` | andromeda | MIT | 3 | sí | no | `158044415af8` |
| `technical-writing` | andromeda | MIT | 3 | sí | no | `734e66581531` |
| `test-writing` | andromeda | MIT | 3 | sí | no | `e4d7eb6f1778` |

## Reglas
- Plantilla: descripción con qué y cuándo; procedimiento; `## Cuándo no usarla`, `## Formato de salida`, `## Verificación` (lint estricto en CI).
- Licencias permitidas: Apache-2.0, BSD-2-Clause, BSD-3-Clause, CC0-1.0, ISC, MIT. Sin licencia clara no entra contenido.
- Ninguna skill integrada lleva scripts ejecutables, y `autoenable` solo aplica a origen verificado.
- **Skills externas**: solo como ADAPTACIÓN reescrita en `config/skills/adaptadas/` (licencia de origen permisiva, repositorio, ruta, commit completo y autor en `metadata.upstream-*`; licencias de origen en `config/skills/adaptadas/NOTICE.md`). Se activan solas solo tras pasar el gate NEW-112 con un modelo real (`gate.json`); hasta entonces, con `/nombre`. El importador (`scripts/import_claude_catalog.py`) y el escáner SEC-10 siguen aplicándose a lo importado.
- Las skills de los plugins propios (`config/plugins/<plugin>/skills`, salvo `claude/`) pasan el lint estricto con plantilla (30-nov, ampliadas el 01-dic con el enfoque de empresa); las de `config/plugins/claude` son copia sin modificar de sus autores y no se reescriben.

## Skills adaptadas de terceros (`config/skills/adaptadas/`)

Reescritas para modelos locales; no son copia literal. Sin red (`andromeda-network: none`) y sin scripts.

| Skill | Origen | Ruta de origen | Commit | Autor | Licencia | Casos | SHA-256 |
|---|---|---|---|---|---|---|---|
| `accesibilidad-web` | addyosmani/agent-skills | `skills/accessibility-engineering` | `57d90c8` | Addy Osmani | MIT → MIT | 21 | `ebaed111c808` |
| `auditoria-de-dependencias` | alirezarezvani/claude-skills | `engineering/skills/dependency-auditor` | `b0f2dfc` | Alireza Rezvani | MIT → MIT | 21 | `88e91d2ffc0e` |
| `auditoria-de-documentacion` | levnikolaevich/claude-code-skills | `plugins/quality-assurance-suite/skills/ln-53-documentation-auditor` | `8098459` | Lev Nikolaevich | MIT → MIT | 21 | `fb048a3e282d` |
| `caza-de-amenazas-en-logs` | alirezarezvani/claude-skills | `engineering-team/skills/threat-detection` | `b0f2dfc` | Alireza Rezvani | MIT → MIT | 20 | `daed9ccb0323` |
| `de-idea-a-diseno` | obra/superpowers | `skills/brainstorming` | `22f0b46` | Jesse Vincent | MIT → MIT | 21 | `cf5dcfd42904` |
| `despliegue-modelo-ml` | alirezarezvani/claude-skills | `engineering-team/skills/senior-ml-engineer` | `b0f2dfc` | Alireza Rezvani | MIT → MIT | 20 | `22bbed4826f3` |
| `diseno-esquema-bd` | alirezarezvani/claude-skills | `engineering/skills/database-schema-designer` | `b0f2dfc` | Alireza Rezvani | MIT → MIT | 20 | `03b8cfe2e0bb` |
| `diseno-rag` | alirezarezvani/claude-skills | `engineering/skills/rag-architect` | `b0f2dfc` | Alireza Rezvani | MIT → MIT | 20 | `537343f3349b` |
| `escribir-para-agentes` | mattpocock/skills | `skills/productivity/writing-for-agents` | `4cf254e` | Matt Pocock | MIT → MIT | 21 | `2e487d748bf3` |
| `instrumentar-observabilidad` | addyosmani/agent-skills | `skills/observability-and-instrumentation` | `57d90c8` | Addy Osmani | MIT → MIT | 21 | `a822ba7d6fc4` |
| `interrogar-un-plan` | mattpocock/skills | `skills/productivity/grilling` | `4cf254e` | Matt Pocock | MIT → MIT | 21 | `b47c4ccaf9bf` |
| `mejorar-arquitectura-del-codigo` | mattpocock/skills | `skills/engineering/improve-codebase-architecture` | `4cf254e` | Matt Pocock | MIT → MIT | 21 | `6bb4760577f1` |
| `mensaje-de-commit` | alirezarezvani/claude-skills | `engineering/skills/commit-craft` | `b0f2dfc` | Alireza Rezvani | MIT → MIT | 21 | `4d0ad61ff393` |
| `modo-conciso` | juliusbrussee/caveman | `skills/caveman` | `c5fea1e` | Julius Brussee | MIT → MIT | 21 | `d1836a2265b4` |
| `naturalizar-texto` | blader/humanizer | `skills/humanizer` | `a7d8ee0` | Siqi Chen | MIT → MIT | 21 | `08e12914dccb` |
| `notas-de-version` | alirezarezvani/claude-skills | `engineering/skills/changelog-generator` | `b0f2dfc` | Alireza Rezvani | MIT → MIT | 21 | `fee0a0726f0e` |
| `onboarding-de-repositorio` | alirezarezvani/claude-skills | `engineering/skills/codebase-onboarding` | `b0f2dfc` | Alireza Rezvani | MIT → MIT | 20 | `39c4016180f7` |
| `perfilado-de-rendimiento` | alirezarezvani/claude-skills | `engineering/skills/performance-profiler` | `b0f2dfc` | Alireza Rezvani | MIT → MIT | 20 | `e4446045a572` |
| `pipeline-ci` | alirezarezvani/claude-skills | `engineering/skills/ci-cd-pipeline-builder` | `b0f2dfc` | Alireza Rezvani | MIT → MIT | 20 | `c43a9205d496` |
| `plan-de-implementacion` | obra/superpowers | `skills/writing-plans` | `22f0b46` | Jesse Vincent | MIT → MIT | 21 | `d99a145adfc4` |
| `plan-de-proyecto` | alirezarezvani/claude-skills | `project-management/skills/senior-pm` | `b0f2dfc` | Alireza Rezvani | MIT → MIT | 21 | `67a88fb9e5aa` |
| `plan-en-archivos` | OthmanAdi/planning-with-files | `skills/planning-with-files` | `fcd8e8c` | Ahmad Adi | MIT → MIT | 20 | `c170a248fd81` |
| `ramas-y-worktrees` | obra/superpowers | `skills/using-git-worktrees` | `22f0b46` | Jesse Vincent | MIT → MIT | 21 | `53a98e310049` |
| `responder-a-revision` | obra/superpowers | `skills/receiving-code-review` | `22f0b46` | Jesse Vincent | MIT → MIT | 21 | `f48ade83aaac` |
| `retirada-y-migracion` | addyosmani/agent-skills | `skills/deprecation-and-migration` | `57d90c8` | Addy Osmani | MIT → MIT | 21 | `d2d150b7f89b` |
| `revision-adversarial` | addyosmani/agent-skills | `skills/doubt-driven-development` | `57d90c8` | Addy Osmani | MIT → MIT | 21 | `49a95a2a5353` |
| `secretos-y-env` | alirezarezvani/claude-skills | `engineering/skills/env-secrets-manager` | `b0f2dfc` | Alireza Rezvani | MIT → MIT | 20 | `dc6f6fbc1a65` |
| `slo-y-alertas` | alirezarezvani/claude-skills | `engineering/skills/observability-designer` | `b0f2dfc` | Alireza Rezvani | MIT → MIT | 20 | `9351a8d34d45` |
| `tdd-rojo-verde` | alirezarezvani/claude-skills | `engineering-team/skills/tdd-guide; engineering-team/skills/red-green-proof` | `b0f2dfc` | Alireza Rezvani; RooAGI (red-green-proof, MIT) | MIT → MIT | 20 | `533d6bd003ac` |
| `verificar-antes-de-terminar` | obra/superpowers | `skills/verification-before-completion` | `22f0b46` | Jesse Vincent | MIT → MIT | 20 | `bbc967322cb9` |

## Skills de plugins de fábrica con gate (`config/plugins/<plugin>/skills`, 01-dic)

Desactivados por defecto; aunque se active el plugin, cada skill sigue pendiente (solo con «/nombre») hasta que un gate NEW-112 con modelo real se registre en `skills/gate.json` del plugin. Procedencia en `config/plugins/<plugin>/PROCEDENCIA.json` y licencias en su `NOTICE.md`.

| Plugin | Skill | Tipo | Origen | Licencia | Casos | SHA-256 |
|---|---|---|---|---|---|---|
| `datos-y-negocio` | `analisis-financiero-basico` | adaptada | alirezarezvani/claude-skills `finance/skills/financial-analyst` @ `b0f2dfc` | MIT → MIT | 21 | `8d4388414be1` |
| `datos-y-negocio` | `definicion-de-kpis` | propia | Andromeda | MIT | 21 | `fe6a85e174f7` |
| `datos-y-negocio` | `forecast-y-presupuesto` | adaptada | alirezarezvani/claude-skills `finance/skills/financial-analyst` @ `b0f2dfc` | MIT → MIT | 21 | `30e76523c322` |
| `datos-y-negocio` | `informe-de-negocio` | propia | Andromeda | MIT | 21 | `9b85cdfd243f` |
| `diseno-y-comunicacion` | `arte-generativo` | propia | Andromeda | MIT | 21 | `37dfae2924cd` |
| `diseno-y-comunicacion` | `comunicacion-interna` | propia | Andromeda | MIT | 21 | `a787af084e5f` |
| `diseno-y-comunicacion` | `direccion-visual` | propia | Andromeda | MIT | 21 | `4ad1bb60ee0d` |
| `diseno-y-comunicacion` | `segunda-mirada` | propia | Andromeda | MIT | 21 | `0999dcd7a944` |
| `diseno-y-comunicacion` | `temas-visuales` | propia | Andromeda | MIT | 21 | `8f53b14ce6a0` |
| `documentacion-corporativa` | `acta-formal-de-reunion` | propia | Andromeda | MIT | 21 | `3da214066bd0` |
| `documentacion-corporativa` | `escritura-es-ca` | propia | Andromeda | MIT | 21 | `dee09cfc00e0` |
| `documentacion-corporativa` | `informe-ejecutivo` | propia | Andromeda | MIT | 21 | `abbdf8fa00cb` |
| `documentacion-corporativa` | `informe-tecnico-de-implantacion` | propia | Andromeda | MIT | 21 | `d9fd28db3c87` |
| `documentacion-corporativa` | `politica-corporativa` | propia | Andromeda | MIT | 21 | `dd09ec84de48` |
| `documentacion-corporativa` | `procedimiento-normalizado-sop` | adaptada | alirezarezvani/claude-skills `business-operations/skills/knowledge-ops` @ `b0f2dfc` | MIT → MIT | 21 | `862a0261379e` |
| `documentacion-corporativa` | `propuesta-comercial` | adaptada | alirezarezvani/claude-skills `business-growth/skills/contract-and-proposal-writer` @ `b0f2dfc` | MIT → MIT | 21 | `34726abcaf36` |
| `documentacion-corporativa` | `respuesta-a-licitacion` | adaptada | alirezarezvani/claude-skills `commercial/skills/rfp-responder` @ `b0f2dfc` | MIT → MIT | 21 | `b2e86accfb12` |
| `formacion-y-capacitacion` | `evaluacion-de-competencias` | propia | Andromeda | MIT | 21 | `f5ab46c202ae` |
| `formacion-y-capacitacion` | `onboarding-de-empleados` | propia | Andromeda | MIT | 21 | `d2f55b525a0a` |
| `gobierno-it-y-cumplimiento` | `analisis-de-riesgos` | propia | Andromeda | MIT | 21 | `0c59bebd7b5d` |
| `gobierno-it-y-cumplimiento` | `auditoria-interna` | adaptada | alirezarezvani/claude-skills `ra-qm-team/skills/isms-audit-expert` @ `b0f2dfc` | MIT → MIT | 21 | `9f7889b3be7f` |
| `gobierno-it-y-cumplimiento` | `ens-cumplimiento` | propia | Andromeda | MIT | 21 | `1589a16bdc9e` |
| `gobierno-it-y-cumplimiento` | `gestion-de-proveedores` | adaptada | alirezarezvani/claude-skills `business-operations/skills/vendor-management` @ `b0f2dfc` | MIT → MIT | 21 | `33299efe38db` |
| `gobierno-it-y-cumplimiento` | `nis2-preparacion` | adaptada | alirezarezvani/claude-skills `ra-qm-team/skills/nis2-readiness` @ `b0f2dfc` | MIT → MIT | 21 | `7e8e9b50379d` |
| `gobierno-it-y-cumplimiento` | `rgpd-lopdgdd` | adaptada | alirezarezvani/claude-skills `ra-qm-team/skills/gdpr-dsgvo-expert` @ `b0f2dfc` | MIT → MIT | 21 | `856b488cc26f` |
| `gobierno-it-y-cumplimiento` | `sgsi-iso27001` | adaptada | alirezarezvani/claude-skills `ra-qm-team/skills/information-security-manager-iso27001` @ `b0f2dfc` | MIT → MIT | 21 | `258fdd39f790` |
| `ingenieria-de-producto` | `contrato-de-calidad` | adaptada | addyosmani/agent-skills `skills/constraint-driven-development` @ `57d90c8` | MIT → MIT | 21 | `6447782cb442` |
| `ingenieria-de-producto` | `cortes-verticales` | adaptada | mattpocock/skills `skills/engineering/to-tickets` @ `4cf254e` | MIT → MIT | 21 | `ee92578e2ba7` |
| `ingenieria-de-producto` | `entrega-incremental` | adaptada | addyosmani/agent-skills `skills/incremental-implementation` @ `57d90c8` | MIT → MIT | 21 | `ff64d80869c4` |
| `ingenieria-de-producto` | `modelado-de-dominio` | adaptada | mattpocock/skills `skills/engineering/domain-modeling` @ `4cf254e` | MIT → MIT | 21 | `362ffd2d91bf` |
| `ingenieria-de-producto` | `prototipo-desechable` | adaptada | mattpocock/skills `skills/engineering/prototype` @ `4cf254e` | MIT → MIT | 21 | `13bb24eeb9f5` |
| `ingenieria-de-producto` | `triaje-de-issues` | adaptada | mattpocock/skills `skills/engineering/triage` @ `4cf254e` | MIT → MIT | 21 | `0c3d633252ae` |
| `metodos-de-trabajo` | `coescribir-documento` | propia | Andromeda | MIT | 21 | `e99daafbaf11` |
| `metodos-de-trabajo` | `demostracion-matematica` | propia | Andromeda | MIT | 21 | `91a47b743f1e` |
| `metodos-de-trabajo` | `desarrollo-de-funcionalidad` | propia | Andromeda | MIT | 21 | `4107a8ebf44e` |
| `metodos-de-trabajo` | `estimar-memoria-de-modelo` | propia | Andromeda | MIT | 21 | `9649072a08eb` |
| `metodos-de-trabajo` | `instrucciones-del-proyecto` | propia | Andromeda | MIT | 21 | `459df472d42f` |
| `metodos-de-trabajo` | `probar-app-web` | propia | Andromeda | MIT | 21 | `c05e41fa7cd1` |
| `metodos-de-trabajo` | `simplificar-codigo` | propia | Andromeda | MIT | 21 | `5f687e909e40` |
| `metodos-de-trabajo` | `trabajar-con-pdf` | propia | Andromeda | MIT | 21 | `bed66651b408` |
| `mlops-datos` | `analisis-estadistico` | adaptada | alirezarezvani/claude-skills `engineering/statistical-analyst/skills/statistical-analyst` @ `b0f2dfc` | MIT → MIT | 21 | `8c7eb064eb9c` |
| `mlops-datos` | `evals-de-prompts` | adaptada | alirezarezvani/claude-skills `engineering/agent-regression-evals/skills/agent-regression-evals` @ `b0f2dfc` | MIT → MIT | 21 | `a5ab0f172673` |
| `mlops-datos` | `evaluacion-de-modelos` | adaptada | alirezarezvani/claude-skills `engineering-team/skills/senior-data-scientist` @ `b0f2dfc` | MIT → MIT | 21 | `9a0ff2de181e` |
| `mlops-datos` | `pipeline-de-datos` | adaptada | alirezarezvani/claude-skills `engineering-team/skills/senior-data-engineer` @ `b0f2dfc` | MIT → MIT | 21 | `1734cf07455e` |
| `mlops-datos` | `seguimiento-de-experimentos` | propia | Andromeda | MIT | 21 | `8bddffa00e51` |
| `oficina-de-proyectos` | `acta-de-constitucion-proyecto` | adaptada | alirezarezvani/claude-skills `project-management/skills/senior-pm` @ `b0f2dfc` | MIT → MIT | 21 | `b200b31e58e1` |
| `oficina-de-proyectos` | `informe-de-estado-a-direccion` | adaptada | alirezarezvani/claude-skills `project-management/skills/senior-pm` @ `b0f2dfc` | MIT → MIT | 21 | `6cbf09558c05` |
| `oficina-de-proyectos` | `registro-de-riesgos-proyecto` | adaptada | alirezarezvani/claude-skills `project-management/skills/senior-pm` @ `b0f2dfc` | MIT → MIT | 21 | `f79b1d48b711` |
| `operaciones-it` | `acuerdos-de-servicio-sla` | propia | Andromeda | MIT | 21 | `36990af749ec` |
| `operaciones-it` | `continuidad-y-dr` | propia | Andromeda | MIT | 21 | `c3ad77c06e48` |
| `operaciones-it` | `gestion-de-cambios-cab` | propia | Andromeda | MIT | 21 | `7878e2678807` |
| `operaciones-it` | `gestion-de-incidencias` | propia | Andromeda | MIT | 21 | `d674ee08b4c3` |
| `operaciones-it` | `postmortem-sin-culpables` | adaptada | alirezarezvani/claude-skills `engineering-team/skills/incident-commander` @ `b0f2dfc` | MIT → MIT | 21 | `312215c7921f` |
| `sysadmin-ciberseguridad` | `docker-y-compose` | adaptada | alirezarezvani/claude-skills `engineering/docker-development/skills/docker-development` @ `b0f2dfc` | MIT → MIT | 21 | `627587802d1a` |
| `sysadmin-ciberseguridad` | `entorno-de-preproduccion` | propia | Andromeda | MIT | 21 | `e405a54cfd92` |
| `sysadmin-ciberseguridad` | `hardening-linux` | propia | Andromeda | MIT | 21 | `4a8405cd0c38` |
| `sysadmin-ciberseguridad` | `kubernetes-basico` | adaptada | alirezarezvani/claude-skills `engineering/helm-chart-builder/skills/helm-chart-builder` @ `b0f2dfc` | MIT → MIT | 21 | `825ad7e919e0` |
| `sysadmin-ciberseguridad` | `redes-y-firewall` | propia | Andromeda | MIT | 21 | `69095fd97173` |
| `sysadmin-ciberseguridad` | `respuesta-incidente-seguridad` | adaptada | alirezarezvani/claude-skills `engineering-team/skills/incident-response` @ `b0f2dfc` | MIT → MIT | 21 | `f2ffd837706b` |
