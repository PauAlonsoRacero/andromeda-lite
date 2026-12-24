# Plugin «metodos-de-trabajo» — atribución y licencias

Plugin de fábrica de Andromeda (licencia MIT del proyecto). Sus ocho skills son **propias**: texto escrito desde cero para
Andromeda (modelos locales, herramientas reales de Andromeda, sin red ni scripts), **inspiradas** en el método de skills públicas
de Anthropic y de Hugging Face publicadas con licencia Apache-2.0 (las de Anthropic, copiadas sin modificar en `config/plugins/claude/`). No copian su texto; se
cita la inspiración en `metadata.andromeda-inspiration` de cada `SKILL.md`.

Todas siguen pendientes (solo con «/nombre») hasta que un gate NEW-112 con modelo real se registre en `skills/gate.json`.

| Skill | Tipo | Inspiración |
|---|---|---|
| coescribir-documento | propia (inspirada) | anthropics/skills, skills/doc-coauthoring (Apache-2.0, Anthropic): flujo en tres fases con prueba de lector; texto propio |
| demostracion-matematica | propia (inspirada) | anthropics/claude-plugins-official, plugins/math-proof, skill solo (Apache-2.0, Anthropic): razonar por etapas con notas y demostración final autocontenida; texto propio |
| desarrollo-de-funcionalidad | propia (inspirada) | anthropics/claude-plugins-official, plugins/feature-dev (Apache-2.0, Anthropic): fases de descubrimiento, exploración, preguntas, arquitectura, implementación y revisión; texto propio |
| instrucciones-del-proyecto | propia (inspirada) | anthropics/claude-plugins-official, plugins/claude-md-management (Apache-2.0, Anthropic): auditoría y mejora del archivo de instrucciones del proyecto; texto propio |
| estimar-memoria-de-modelo | propia (inspirada) | huggingface/skills, skills/hf-mem (Apache-2.0, Hugging Face): estimar pesos, caché KV y margen sin descargar el modelo; reescrita para Ollama local; texto propio |
| probar-app-web | propia (inspirada) | anthropics/skills, skills/webapp-testing (Apache-2.0, Anthropic): pruebas de aplicaciones web locales con Playwright; texto propio |
| simplificar-codigo | propia (inspirada) | anthropics/claude-plugins-official, plugins/code-simplifier (Apache-2.0, Anthropic): simplificar sin cambiar el comportamiento; texto propio |
| trabajar-con-pdf | propia (inspirada) | anthropics/skills, skills/pdf (Apache-2.0, Anthropic): tareas habituales con PDF; reescrita para las herramientas de Andromeda |

Orígenes de la inspiración: repositorios públicos `anthropics/skills` y `anthropics/claude-plugins-official`,
Copyright Anthropic, PBC, Apache License 2.0 (texto completo en `config/plugins/claude/*/LICENSE`).

Ronda 6 (15-dic): `estimar-memoria-de-modelo` se inspira en el repositorio público `huggingface/skills` (Copyright Hugging Face, Apache License 2.0; mismo texto de licencia que `config/plugins/claude/*/LICENSE`). No usa la herramienta hf-mem ni la red: calcula con los metadatos locales de Ollama.
