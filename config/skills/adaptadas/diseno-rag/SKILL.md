---
name: diseno-rag
description: "Diseña y evalúa un sistema RAG local: troceado según el corpus, modelo de embeddings por niveles, búsqueda híbrida, reranking y métricas de recuperación (precision@k, recall@k, MRR). Úsala cuando quieran consultar sus documentos con un LLM, elegir embeddings o base vectorial, o cuando el RAG no encuentra el contexto correcto."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "list_dir find_files read_file search_docs run_analysis"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Diseño de RAG"
  andromeda-triggers: "rag retrieval augmented generation embeddings embedding chunking troceado base vectorial vector store vectorial reranking reranker búsqueda híbrida recuperación precision@k recall@k mrr qdrant chroma faiss pgvector pdfs"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering/skills/rag-architect"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Decide con el corpus real y termina siempre con una evaluación.

1. **Corpus**: tipos, número de documentos y tamaño medio (`list_dir`, `find_files`, y 2–3 muestras con `read_file`).
2. **Troceado** según el tipo:
   - Texto corrido: 300–800 tokens con 10–15 % de solapamiento.
   - Markdown o manuales con títulos: por sección.
   - Código: por función o clase. Tablas y CSV: por fila o grupo, nunca como texto libre.
3. **Embeddings por niveles** (verifica lo instalado con `ollama list`; no afirmes que uno es «el mejor» ni des precios):
   - Rápido local: familia MiniLM, bge-small, nomic-embed-text.
   - Equilibrado local: bge-large, e5-large. Multilingüe si hay español o catalán.
4. **Recuperación**: híbrida (BM25 + vectores) si hay nombres propios, códigos o siglas; k = 5–10; reranker si la precisión es baja.
5. **Evalúa siempre**: 15–30 preguntas con sus documentos relevantes conocidos; calcula precision@5, recall@10 y MRR con `run_analysis`. Objetivo orientativo: precision@5 ≥ 0,8 y recall@10 ≥ 0,85.
6. **Si no llega**: mira los fallos y cambia UNA variable cada vez (troceado, embeddings, híbrida, reranker).
Andromeda ya trae RAG local: prueba con `search_docs` sobre los documentos indexados antes de montar otro.

## Ejemplo
| Pregunta | Relevantes | Top-5 recuperados | P@5 | Rango 1.º relevante |
|---|---|---|---|---|
| ¿Plazo de devolución? | politica.md#devoluciones | politica.md#devoluciones, faq.md#envios… | 0,2 | 1 |

## Cuándo no usarla
Si solo quieren buscar algo en sus documentos ahora (usa `search_docs`) o investigar en la web.

## Formato de salida
Decisiones (troceado, embeddings, recuperación) con su motivo, tabla de evaluación y la siguiente variable a cambiar.

## Verificación
Hay métricas calculadas sobre preguntas con respuesta conocida; ningún modelo se recomienda sin comprobar que está disponible.
