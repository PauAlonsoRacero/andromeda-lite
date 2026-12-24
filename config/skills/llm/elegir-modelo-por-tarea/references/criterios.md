# Criterios de elección (sin cifras: las cifras salen del perfil medido)

| Tarea | Requisito mínimo | Desempate |
|---|---|---|
| Agente con herramientas | clase «adaptado» en el modo medido | éxito de tools en la misma suite, después latencia p50 |
| Código | éxito medido en la suite code | energía por tarea |
| Chat | cualquier clase | tok/s medidos |
| Contexto largo | contexto efectivo MEDIDO | si no está medido: no elegir por contexto |
| Salida estructurada | cribado structured superado | éxito de tools en structured |

Una comparación solo vale entre resultados de la misma suite, perfil del banco y equipo de medición.

## Gama y generación (01-dic, lote CATALOGO-GAMAS-01DIC)
- Antes de comparar, filtra por la **gama** que admite el equipo (bajo ≤ 8 GB, medio ≤ 16, alto ≤ 30, extremo > 30 de memoria a 8k;
  `GET /api/models/recommend` → `gama` y `por_gama`). La gama es una estimación de memoria, no una medida de calidad.
- Un modelo de **legado** (generación antigua: gemma3, phi3.5, qwen2.5/qwen3, llama3.x, mistral…) solo si ya está instalado y nada
  vigente lo sustituye; propone su `sustituto`.
- Un modelo **sin medir** puede recomendarse, pero dilo; la `hipotesis_familia` (perfil medido de otro modelo de su familia) es solo
  una hipótesis hasta medirlo con `python -m eval.evaluar --candidatos`.
