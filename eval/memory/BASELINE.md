# Línea base de memoria (antes de tocar `memory/store.py`) — 2026-10-19

`eval/memory/run.py`, 50 casos (5 habilidades × 10, castellano y catalán), k = 3.
**Sin Ollama**: mide el camino por palabras (`text`) y un embedding léxico con hash (`hash`); NO la calidad semántica real.

| Habilidad | text | hash |
|---|---|---|
| extracción | 0,40 | 0,60 |
| entre sesiones | 0,00 | 0,00 |
| temporal | 0,30 | 0,30 |
| actualización | 0,00 | 0,00 |
| abstención | 1,00 | 1,00 |
| **global** | **0,34** | **0,38** |

Tasa de falsos recuerdos: 0 % (con umbrales altos casi nunca devuelve nada: también falla en recall).
La medida con modelo real (`--mode ollama`) queda pendiente de la máquina de Pau.


# Después de la reescritura de memoria (1.2.0) — mismas 50 casos, k = 3

| Habilidad | text antes → después | hash antes → después |
|---|---|---|
| extracción | 0,40 → 1,00 | 0,60 → 1,00 |
| entre sesiones | 0,00 → 0,60 | 0,00 → 0,60 |
| temporal | 0,30 → 1,00 | 0,30 → 1,00 |
| actualización | 0,00 → 0,90 | 0,00 → 0,80 |
| abstención | 1,00 → 1,00 | 1,00 → 1,00 |
| **global** | **0,34 → 0,90** | **0,38 → 0,88** |

Falsos recuerdos: 0 % antes y después.

**Cómo leer estas cifras (límites):**
- Yo escribí la eval y el algoritmo: es una eval **sintética** y la mejora puede ser optimista. No es LongMemEval.
- Sin Ollama no mide calidad semántica; los fallos que quedan (entre sesiones, algún caso de actualización) son de vocabulario
  distinto entre pregunta y recuerdo: justo donde deben ayudar los embeddings reales. `--mode ollama` no se ha ejecutado.
- El orden de modelos de embeddings (qwen3-embedding > bge-m3 > granite > nomic-v2-moe > nomic) NO está validado con medición:
  hay que lanzar `python eval/memory/run.py --mode ollama --tag <modelo>` con cada candidato instalado y cambiar el
  predeterminado sólo si la mejora es clara (§4.17-1). Matryoshka (256–512 dim) tampoco se ha probado.
- Rendimiento (5.000 recuerdos × 768 dim, Python puro con `array` + `math.sumprod`, esta máquina de pruebas): primera búsqueda
  ≈ 302 ms, siguientes ≈ 113 ms. No es la máquina de Pau.


# MEM-LEX + MEM-MQ (30-nov) — mismos 50 casos, k = 3, sin Ollama

| Habilidad | text antes → después | hash antes → después |
|---|---|---|
| entre sesiones | 0,60 → 0,70 | 0,60 → 0,70 |
| resto | sin cambios | sin cambios |
| **global** | **0,90 → 0,92** | **0,88 → 0,90** |

Falsos recuerdos: 0 % antes y después. Lo que se arregla es mul-05 («ordinador» ≈ «portàtil», conceptos es/ca/en). mul-02/03/06
siguen fallando: necesitan semántica real («Quin sou» ≈ «Em dic Pau»). La búsqueda por partes (MEM-MQ) no cambia estas cifras en
modo text/hash (aquí no hay dilución del vector); su efecto se mide en el Mac con `--mode ollama` frente a `--sin-multiconsulta`.
Banco aparte `cases_vocab.jsonl` (16 casos, 6 de abstención; escrito DESPUÉS del léxico, no es un conjunto ciego):
vocabulario 0,00 → 1,00, abstención 1,00 → 1,00 (`--cases eval/memory/cases_vocab.jsonl`, con y sin `--sin-lexico`).
