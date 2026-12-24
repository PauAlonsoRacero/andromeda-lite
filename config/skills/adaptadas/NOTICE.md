# Skills adaptadas de terceros — atribución y licencias

Las skills de esta carpeta son ADAPTACIONES reescritas para Andromeda (modelos locales pequeños, herramientas reales de
Andromeda, sin red ni scripts) a partir de skills publicadas con licencia MIT. No son copias literales. La procedencia exacta
de cada una (repositorio, ruta, commit y autor) está en `PROCEDENCIA.json` y en `metadata.upstream-*` de cada `SKILL.md`.
Las adaptaciones se distribuyen con licencia MIT, conservando los avisos de copyright de origen que se reproducen abajo.

| Origen | Commit | Copyright | Licencia | Skills |
|---|---|---|---|---|
| https://github.com/alirezarezvani/claude-skills | b0f2dfc1c27038155a910f7bc045d68b6e583a93 | Copyright (c) 2025 Alireza Rezvani | MIT | auditoria-de-dependencias, caza-de-amenazas-en-logs, despliegue-modelo-ml, diseno-esquema-bd, diseno-rag, mensaje-de-commit, notas-de-version, onboarding-de-repositorio, perfilado-de-rendimiento, pipeline-ci, plan-de-proyecto, secretos-y-env, slo-y-alertas, tdd-rojo-verde |
| (dentro del anterior) `engineering-team/skills/red-green-proof` | b0f2dfc1c27038155a910f7bc045d68b6e583a93 | Copyright © 2026 RooAGI | MIT | tdd-rojo-verde |
| https://github.com/OthmanAdi/planning-with-files | fcd8e8c6657043b540e92665af2dff56237aa221 | Copyright (c) 2026 Ahmad Adi | MIT | plan-en-archivos |
| https://github.com/obra/superpowers | 22f0b463e7a5e579904dd6211a520321035526f7 | Copyright (c) 2025 Jesse Vincent | MIT | de-idea-a-diseno, plan-de-implementacion, ramas-y-worktrees, responder-a-revision, verificar-antes-de-terminar |
| https://github.com/levnikolaevich/claude-code-skills | 809845957a79a8e470d97a794ab7f19fa4f246b7 | Copyright (c) 2026 Lev Nikolaevich | MIT | auditoria-de-documentacion |
| https://github.com/cloudflare/security-audit-skill | 8304034de403082b389a20eeef0e19ad4bc2078c | Copyright (c) 2025-2026 Cloudflare, Inc. | MIT | auditoria-de-seguridad-verificada |
| https://github.com/mattpocock/skills | 4cf254eb8ad1036500595515332f8b3030c25cce | Copyright (c) 2026 Matt Pocock | MIT | interrogar-un-plan, escribir-para-agentes, mejorar-arquitectura-del-codigo |
| https://github.com/addyosmani/agent-skills | 57d90c8b288b6d87787e6451f24af6e095ef4488 | Copyright (c) 2025 Addy Osmani | MIT | revision-adversarial, accesibilidad-web, retirada-y-migracion, instrumentar-observabilidad |
| https://github.com/juliusbrussee/caveman | c5fea1e0b4f1a619f1c92f0ca5faa78d746bff97 | Copyright (c) 2026 Julius Brussee | MIT | modo-conciso |
| https://github.com/blader/humanizer | a7d8ee075f06e624024beac0d4485b179a5e16ab | Copyright (c) 2025 Siqi Chen | MIT | naturalizar-texto |

Ronda 2 (01-dic): `plan-de-implementacion` integra también `skills/executing-plans`, `ramas-y-worktrees` integra
`skills/finishing-a-development-branch` y `responder-a-revision` integra `skills/requesting-code-review` (mismo repositorio y
commit). La skill propia `debugging` (config/skills/debugging) sigue el proceso de 4 fases de `skills/systematic-debugging` con texto
propio.

Ronda 5 (15-dic): diez skills más adaptadas de cinco repositorios con licencia MIT (filas nuevas de la tabla). `modo-conciso`
procede de un repositorio con doble licencia (MIT o Apache-2.0): se usa la MIT. Rutas de origen exactas en `metadata.upstream-path`.

## Texto de la licencia MIT (común a todos los orígenes)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
