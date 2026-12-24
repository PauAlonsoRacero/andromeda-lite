---
name: estimar-memoria-de-modelo
description: "Estima cuánta memoria necesita un modelo local para cargarse con un contexto dado (pesos según la cuantización, caché KV y margen del motor) a partir de los metadatos que da Ollama, y dice si cabe en el equipo, con qué contexto máximo y qué cuantización conviene; si hay una medición propia, manda la medición. Úsala cuando pregunten cuánta memoria o VRAM necesita un modelo, si cabe en su equipo o qué cuantización elegir."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "run_command read_file skill_resource"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Estimar memoria de un modelo"
  andromeda-triggers: "cuánta memoria necesita cuánta vram vram necesaria cabe el modelo cabe en memoria gb de memoria unificada cuantización q4_k_m q8_0 caché kv kv cache contexto máximo que cabe gguf tamaño del modelo en memoria how much vram does it fit quantization memòria del model"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: texto escrito para Andromeda (licencia del proyecto)"
  andromeda-inspiration: "huggingface/skills, skills/hf-mem (Apache-2.0, Hugging Face): estimar pesos, caché KV y margen sin descargar el modelo; reescrita para Ollama local; texto propio"
---
Objetivo: una cifra con su desglose y su incertidumbre, no un «debería caber».

1. **Mira si ya está medido**: Andromeda guarda mediciones propias (por ejemplo en config/inference_measured.json y eval/results/). Si hay una para ese modelo y contexto, léela con `read_file` y úsala: una medición gana a cualquier fórmula.
2. **Metadatos**: con permiso, `run_command` con `ollama show --verbose <modelo>` (solo lectura). Anota: parámetros, cuantización, capas (block_count), cabezas KV (head_count_kv), dimensión por cabeza (key_length o embedding_length / head_count) y contexto máximo. Si el modelo no está descargado, pide esos datos o usa la ficha que te pasen; no descargues nada.
3. **Calcula** con `references/formulas.md`: pesos, caché KV para el contexto pedido y margen del motor. Da cada término en GiB.
4. **Compara con la memoria utilizable**: en Mac con memoria unificada, la GPU no puede usar toda la RAM; usa el límite que el sistema expone o el que la persona te dé, y resta lo que ya ocupan otras apps. Nunca propongas cambiar límites del sistema con sudo.
5. **Responde**: cabe / no cabe / justo, el contexto máximo que cabe y, si no cabe, alternativas ordenadas (contexto menor, caché KV cuantizada, cuantización menor, modelo menor) con lo que cuesta cada una en calidad.
6. **Avisa de la incertidumbre**: ±10–15 % en pesos y más en arquitecturas híbridas o MoE; recomienda medir con el banco de inferencia de Andromeda antes de fijar un valor.

## Ejemplo
Modelo de 8 B en Q4_K_M, 32 capas, 8 cabezas KV de 128, contexto 32.768, caché f16: pesos ≈ 8·4,85/8 ≈ 4,9 GB (4,5 GiB); KV ≈ 2·32·8·128·32.768·2 B = 4,0 GiB; margen ≈ 0,6 GiB → ≈ 9,1 GiB. Con 16 GiB utilizables cabe; a 131.072 de contexto la KV sube a 16 GiB y no cabe salvo con caché q8_0 (≈8,5 GiB) o contexto 65.536.

## Versión compacta
Busca primero una medición propia. Si no hay, saca capas, cabezas KV y cuantización de `ollama show --verbose`. Suma pesos + caché KV + margen con `references/formulas.md`. Di si cabe, el contexto máximo y la alternativa si no cabe. Es una estimación: recomienda medir.

## Ampliación
- MoE: los pesos cuentan todos los expertos (todos se cargan), aunque solo se activen unos pocos por token.
- Modelos híbridos con capas recurrentes o de espacio de estados: la caché KV solo cuenta las capas de atención; consulta cuántas son.
- Varios modelos a la vez: Andromeda carga uno solo; si la persona usa otro motor en paralelo, suma ambos.
- Visión: añade el codificador de imagen (proyector) como pesos aparte.

## Cuándo no usarla
Para elegir qué modelo es mejor para una tarea (elegir-modelo-por-tarea) o para medir rendimiento real (banco de inferencia de Andromeda).

## Formato de salida
Tabla con pesos, caché KV, margen y total en GiB; veredicto; contexto máximo; alternativas; nota de incertidumbre.

## Verificación
Cada término sale de un metadato citado o de una medición, la cuenta se puede repetir y no se recomienda ningún cambio de límites del sistema.
