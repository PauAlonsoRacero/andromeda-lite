---
name: analisis-estadistico
description: "Decide si una diferencia es real o ruido: elige el contraste (proporciones, t de Welch, chi-cuadrado, Mann-Whitney), calcula p-valor, intervalo de confianza y tamaño del efecto, dimensiona la muestra de un experimento y separa significación de relevancia práctica. Úsala cuando pidan un contraste de hipótesis, analizar un test A/B o calcular el tamaño muestral."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "run_analysis query_data read_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Contrastes de hipótesis y tests A/B"
  andromeda-triggers: "contraste de hipótesis contraste p-valor pvalor significativo significativa significación test a/b ab test intervalo de confianza tamaño muestral tamaño del efecto t de student welch chi-cuadrado mann-whitney hypothesis test significance sample size prova d'hipòtesi"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering/statistical-analyst/skills/statistical-analyst"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
1. **Pregunta y métrica**: qué se compara, en qué unidad y cuál es la hipótesis nula. Fija alfa (0,05) ANTES de mirar resultados.

Entorno de empresa: entornos separados (desarrollo, preproducción, producción), paso a producción aprobado por alguien distinto de quien entrena y registro de datos, versión y métricas como evidencia.

2. **Elige el contraste**:
   | Caso | Métrica | Contraste |
   |---|---|---|
   | Conversión A/B (sí o no) | proporción | z de dos proporciones |
   | Tiempo, importe, nota | media | t de Welch |
   | Varias categorías | recuentos | chi-cuadrado |
   | Muestra pequeña o muy asimétrica | rangos | Mann-Whitney U |
3. **Supuestos**: independencia (nada de usuarios repetidos ni datos agrupados por centro sin tenerlo en cuenta), tamaño (n ≥ 30 por grupo o revisar normalidad), colas pesadas (logaritmo o media recortada) y nada de mirar a mitad del experimento sin corrección.
4. **Calcula** con `run_analysis` (scipy o statsmodels si están; si no, fórmulas con math) o agrega antes con `query_data`: estadístico, p-valor, IC del 95 % de la diferencia y tamaño del efecto (d de Cohen: 0,2 pequeño, 0,5 medio, 0,8 grande; o diferencia relativa).
5. **Decide**: p < alfa y efecto relevante → adelante; p < alfa con efecto despreciable → no compensa; p ≥ alfa → sin evidencia (ampliar si la potencia era baja, o descartar). Nunca «demuestra que no hay efecto».
6. **Antes de lanzar**: tamaño muestral con alfa, potencia (0,8) y el efecto mínimo que importa; duración = muestra ÷ tráfico diario, en semanas completas.

## Ejemplo
A: 480/10 000 (4,8 %); B: 560/10 000 (5,6 %). z ≈ 2,55, p ≈ 0,011, IC 95 % de la diferencia ≈ [0,2; 1,4] puntos → significativo; +0,8 puntos (+17 % relativo) es relevante → adoptar B.

## Cuándo no usarla
Para describir o explorar un dataset sin una pregunta concreta (análisis de datos) o para métricas de un modelo de ML (evaluación de modelos).

## Formato de salida
Contraste usado y por qué, tabla con estadístico, p, IC y efecto, y la decisión en una frase.

## Verificación
Los números salen de `run_analysis` y no de cabeza; alfa se fijó antes; el IC y el efecto acompañan siempre al p-valor.
