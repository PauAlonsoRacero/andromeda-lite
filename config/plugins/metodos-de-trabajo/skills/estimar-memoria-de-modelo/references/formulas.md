# Fórmulas de memoria (motor tipo llama.cpp / Ollama)

Unidades: 1 GiB = 2^30 bytes. Redondea al final, no en cada paso.

## Pesos
pesos (bytes) ≈ parámetros × bits por peso / 8

Bits por peso efectivos aproximados (incluyen escalas de bloque):
- F16 / BF16: 16
- Q8_0: 8,5
- Q6_K: 6,6
- Q5_K_M: 5,7
- Q4_K_M: 4,85
- Q4_0: 4,5
- Q3_K_M: 3,9
- Q2_K: 3,4
- IQ4_XS: 4,25

Si el archivo GGUF está en disco, su tamaño es la mejor estimación de los pesos (pesos ≈ tamaño del archivo).

## Caché KV
kv (bytes) = 2 × capas_de_atención × cabezas_kv × dim_cabeza × contexto × bytes_por_elemento × secuencias

- 2 = una K y una V.
- cabezas_kv: con atención agrupada (GQA) es menor que el número de cabezas; usa head_count_kv.
- dim_cabeza: key_length si existe; si no, embedding_length / head_count.
- bytes_por_elemento: f16 = 2; q8_0 ≈ 1,06; q4_0 ≈ 0,56.
- secuencias: peticiones en paralelo (1 en Andromeda salvo que se configure otra cosa).
- Atención con ventana deslizante en parte de las capas: esas capas solo guardan la ventana, no todo el contexto.

## Margen del motor
- Búfer de cómputo: ≈ 0,3–1,5 GiB; crece con el lote y con el contexto.
- Proyector de visión si lo hay: su tamaño en disco.
- Usa 0,6 GiB para modelos ≤ 14 B y 1,2 GiB para mayores si no tienes medición.

## Total y contexto máximo
total = pesos + kv + margen
contexto_máximo = (memoria_utilizable − pesos − margen) / (2 × capas × cabezas_kv × dim_cabeza × bytes_por_elemento)
Redondea hacia abajo a un múltiplo de 1.024.

## Memoria utilizable
- Mac con memoria unificada: la GPU tiene un límite propio por debajo de la RAM total; deja además 4–6 GiB para el sistema y las apps.
- GPU dedicada: VRAM total menos lo que ya usa el escritorio.
- Si el total supera la memoria de la GPU, el motor reparte capas en CPU: funciona, pero mucho más lento. Dilo.

## Ejemplo numérico
70 B en Q4_K_M: pesos ≈ 70 × 4,85 / 8 = 42,4 GB ≈ 39,5 GiB. 80 capas, 8 cabezas KV, dim 128, contexto 8.192, f16: kv = 2·80·8·128·8.192·2 = 2,5 GiB. Margen 1,2 → 43,2 GiB. En un equipo de 48 GB no cabe holgado: queda justo y sin margen para el sistema.
