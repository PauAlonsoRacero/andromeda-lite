---
name: razonamiento-con-verificador
description: "Resuelve problemas de varios pasos con un modelo local generando la respuesta y comprobándola aparte (cálculo, prueba o segunda pasada). Úsala cuando haya cálculos, lógica o pasos encadenados donde un error intermedio arruina el resultado, o pidan verificar una solución."
license: MIT
metadata:
  version: "1.0.0"
  andromeda-model-profile: "true"
  andromeda-triggers: razonamiento razonar verificar verificador comprobar comprueba calculo cálculo problema pasos logica lógica matematicas matemáticas demostrar step by step verify
---
Para razonar con verificador:

1. Divide el problema en pasos cortos y numerados; escribe el resultado intermedio de cada uno.
2. Verifica con un medio independiente: cálculo con herramienta (run_code o analizador), sustitución en la ecuación, test o lectura de la fuente.
3. Si la verificación discrepa, corrige SOLO el paso que falla y vuelve a verificar; máximo dos vueltas.
4. Ajusta el nivel de pensamiento al que el banco midió para el modelo en esa tarea; si es «no medido», no subas el nivel a ciegas.
5. Deja constancia de qué se verificó y qué no.

## Cuándo no usarla
Preguntas de un paso o de opinión, donde verificar no cambia nada.

## Formato de salida
Respuesta final, pasos numerados y una línea «Verificado con: …» o «No verificado: …».

## Verificación
El resultado final coincide con la comprobación independiente; ningún paso se da por bueno sin ella.
