# Plugin «diseno-y-comunicacion» — atribución y licencias

Plugin de fábrica de Andromeda (licencia MIT del proyecto). Sus cinco skills son **propias**: texto escrito desde cero para
Andromeda (modelos locales, artefactos de Andromeda sin recursos externos, sin red ni scripts), **inspiradas** en el método de
skills públicas de Anthropic publicadas con licencia Apache-2.0. No copian su texto; los diez temas de `temas-visuales` tienen
nombres, colores y fuentes propios. Se cita la inspiración en `metadata.andromeda-inspiration` de cada `SKILL.md`.

Todas siguen pendientes (solo con «/nombre») hasta que un gate NEW-112 con modelo real se registre en `skills/gate.json`.

| Skill | Tipo | Inspiración |
|---|---|---|
| arte-generativo | propia (inspirada) | anthropics/skills, skills/algorithmic-art (Apache-2.0, Anthropic) |
| comunicacion-interna | propia (inspirada) | anthropics/skills, skills/internal-comms (Apache-2.0, Anthropic) |
| direccion-visual | propia (inspirada) | anthropics/skills, skills/frontend-design (Apache-2.0, Anthropic) |
| segunda-mirada | propia (inspirada) | anthropics/skills, skills/discernment-nudge (Apache-2.0, Anthropic) |
| temas-visuales | propia (inspirada) | anthropics/skills, skills/theme-factory (Apache-2.0, Anthropic) |

Origen de la inspiración: repositorio público `anthropics/skills`, Copyright Anthropic, PBC, Apache License 2.0
(texto completo de la licencia en `config/plugins/claude/*/LICENSE`).
