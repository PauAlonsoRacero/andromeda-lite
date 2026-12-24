# Licencias de modelos (guardia de la Fase 0.5)

Andromeda **no empaqueta pesos**: el usuario los descarga con Ollama. Aun así, el catálogo recomendado no puede sugerir modelos con licencia
no comercial o restrictiva. `scripts/check_model_catalog.py` falla (código de salida 1) si encuentra:

- nombres/familias en la lista de prohibidos: Jina (rerankers y embeddings, CC BY-NC), xLAM, EmbeddingGemma, FunctionGemma;
- una licencia declarada con «CC BY-NC», «non-commercial», «research only», AGPL, SSPL o BUSL;
- una ficha sin licencia.

## Qué se ha leído y qué no (28-oct-2026)

| Dato | Estado |
|---|---|
| Campo `license` de cada ficha de `core/model_catalog.py` | **Metadato de la ficha**, escrito a mano. **No** se ha leído el `LICENSE` de los pesos de ningún modelo. |
| Gemma 4 (`gemma4:*`) | La ficha dice «Gemma». Fuentes secundarias (prensa tecnológica, no el repositorio de Google) dicen que **Gemma 4 pasa a Apache 2.0**. **Pendiente de verificar contra el LICENSE oficial** antes de fijar `gemma4:12b` como modelo por defecto (0.6.3 / P9). |
| Gemma 3, Gemma 2, CodeGemma | Condiciones propias de Gemma (uso comercial permitido con política de uso; **no** es NC). No están prohibidas por la guardia. |
| Llama 2 / 3.x, DeepSeek | Licencias propias con cláusulas de uso; se muestran tal cual en la ficha. Revisar antes de la 1.2 final. |
| `nomic-embed-text` | Apache 2.0 según la ficha; no verificado en el archivo. |

La guardia es una red de seguridad, no una auditoría legal. Para cada fila de `config/models_default.yaml` (Fase 6) se leerá el LICENSE del repositorio del modelo y se anotará aquí la fecha y la URL.


## Tabla de licencias de pesos (Fase 8.2) — estado a 2026-10-29
`LEÍDO` = leí el LICENSE oficial; `SECUNDARIA` = lo cuenta un medio o una ficha de terceros. **Ninguna fila está en `LEÍDO` todavía.**

| Modelo | Licencia según la fuente | Nivel | ¿Redistribuible por Andromeda? | ¿Recomendable por defecto? |
|---|---|---|---|---|
| Gemma 4 (`gemma4:12b`) | Apache 2.0 (The Register / prensa técnica) | SECUNDARIA | Andromeda no redistribuye pesos | **Con aviso** hasta leer el LICENSE oficial (Ollama no es accesible desde mi entorno; no pude verlo) |
| `gpt-oss:20b` | Apache 2.0 (según el maestro/ficha) | SIN VERIFICAR | no aplica | Con aviso |
| `phi3.5:3.8b` | MIT (ficha de Ollama, de memoria) | SIN VERIFICAR | no aplica | Con aviso |
| Gemma 3 (`gemma3:27b`) | Términos propios de Gemma (uso comercial con política de uso) | SECUNDARIA | no aplica | Con aviso |
| Qwen3.6-27B | `apache-2.0` en los metadatos de un espejo GGUF (Unsloth) | SECUNDARIA | no aplica | Con aviso; leer el repo oficial de Qwen |
| Llama Prompt Guard 2 | Llama 4 Community License («Built with Llama», política de uso, acceso con formulario) | SECUNDARIA (maestro) | **No**: no se empaqueta ni se descarga solo | Solo como detector opcional que el usuario descarga, nunca defensa principal |
| EmbeddingGemma / FunctionGemma | Licencia antigua de Gemma hasta demostrar lo contrario | SIN VERIFICAR | — | **Prohibidos** por la guardia (0.5) |
| `nomic-embed-text` | Apache 2.0 (ficha) | SIN VERIFICAR | no aplica | Sí (arranque), con aviso |

El recomendador (`app/models/defaults.py`) marca `license_warning` en toda fila con `license_checked: false` (hoy, todas). Cambiar una fila a `true` exige anotar aquí la fecha, la URL y el hash del LICENSE leído.
