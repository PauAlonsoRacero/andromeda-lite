# Plugin «documentacion-corporativa» — atribución y licencias

Plugin de fábrica de Andromeda (licencia MIT del proyecto). Sus skills son de dos tipos:

- **Adaptadas**: REESCRITAS para Andromeda (modelos locales, herramientas reales, sin red ni scripts) a partir de skills con licencia MIT;
  no son copia literal. Procedencia en `PROCEDENCIA.json` y en `metadata.upstream-*` de cada `SKILL.md`.
- **Propias**: escritas desde cero para Andromeda (`metadata.andromeda-authorship`), con la licencia del proyecto.

Todas siguen pendientes (solo con «/nombre») hasta que un gate NEW-112 con modelo real se registre en `skills/gate.json`.

| Skill | Tipo | Origen | Ruta de origen | Commit | Copyright | Licencia |
|---|---|---|---|---|---|---|
| procedimiento-normalizado-sop | adaptada | https://github.com/alirezarezvani/claude-skills | `business-operations/skills/knowledge-ops` | b0f2dfc1c27038155a910f7bc045d68b6e583a93 | Copyright (c) 2025 Alireza Rezvani | MIT |
| propuesta-comercial | adaptada | https://github.com/alirezarezvani/claude-skills | `business-growth/skills/contract-and-proposal-writer` | b0f2dfc1c27038155a910f7bc045d68b6e583a93 | Copyright (c) 2025 Alireza Rezvani | MIT |
| respuesta-a-licitacion | adaptada | https://github.com/alirezarezvani/claude-skills | `commercial/skills/rfp-responder` | b0f2dfc1c27038155a910f7bc045d68b6e583a93 | Copyright (c) 2025 Alireza Rezvani | MIT |
| acta-formal-de-reunion | propia | Andromeda | — | — | Copyright (c) 2026 Pau (Pablo Alonso) | MIT |
| escritura-es-ca | propia | Andromeda | — | — | Copyright (c) 2026 Pau (Pablo Alonso) | MIT |
| informe-ejecutivo | propia | Andromeda | — | — | Copyright (c) 2026 Pau (Pablo Alonso) | MIT |
| informe-tecnico-de-implantacion | propia | Andromeda | — | — | Copyright (c) 2026 Pau (Pablo Alonso) | MIT |
| politica-corporativa | propia | Andromeda | — | — | Copyright (c) 2026 Pau (Pablo Alonso) | MIT |

## Texto de la licencia MIT de origen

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
