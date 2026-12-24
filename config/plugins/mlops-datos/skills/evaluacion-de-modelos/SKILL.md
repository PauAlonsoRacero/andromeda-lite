---
name: evaluacion-de-modelos
description: "Evalúa modelos de ML sin engañarse: partición correcta (temporal, agrupada o estratificada), validación cruzada, línea base, métrica adecuada al problema y al desequilibrio, umbral de decisión, detección de data leakage y errores por segmento. Úsala cuando pidan evaluar o comparar modelos de clasificación o regresión, elegir métricas o sospechen sobreajuste."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "run_analysis read_file query_data"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Evaluación de modelos de ML"
  andromeda-triggers: "evaluar el modelo evaluación del modelo métricas de evaluación validación cruzada cross validation sobreajuste overfitting data leakage leakage matriz de confusión precisión recall f1 roc auc curva pr desbalanceo umbral de decisión rmse avaluar el model"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering-team/skills/senior-data-scientist"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
1. **Partición antes de mirar nada**: entrenamiento, validación y prueba. Datos con tiempo → partición temporal (el futuro nunca entrena); varias filas por persona o centro → partición agrupada; clases desequilibradas → estratificada. La prueba se usa UNA vez, al final.

Entorno de empresa: entornos separados (desarrollo, preproducción, producción), paso a producción aprobado por alguien distinto de quien entrena y registro de datos, versión y métricas como evidencia.

2. **Fuga de información (leakage)**: variables que no existirían al predecir (fechas posteriores, IDs que codifican el resultado), escalado o imputación ajustados con todo el conjunto (deben ir dentro del pipeline de cada pliegue) y duplicados entre particiones. Una métrica «demasiado buena» se investiga.
3. **Línea base**: clase mayoritaria o media, una regla simple y el modelo actual. Sin superar la base, no hay modelo.
4. **Métrica según el coste del error**: clasificación equilibrada → exactitud y F1; desequilibrada → precisión, recall, F1 de la clase rara y AUC-PR (la ROC engaña con mucho desequilibrio); regresión → MAE (interpretable) y RMSE (castiga errores grandes); probabilidades → calibración (Brier).
5. **Validación cruzada** (k = 5) para estimar media y desviación; compara modelos con los mismos pliegues.
6. **Umbral**: elígelo en validación según el coste de falsos positivos y negativos; no te quedes en 0,5 por defecto.
7. **Errores por segmento**: por clase, rango, grupo o fecha; busca dónde falla y si perjudica a algún grupo.
8. Calcula todo con `run_analysis` (scikit-learn si está; datos agregados con `query_data`) y guarda la tabla.

## Ejemplo
Fraude al 1 %: exactitud 0,99 = un modelo que siempre dice «no». Con AUC-PR 0,42 frente a 0,01 de la base y umbral 0,3 (recall 0,71, precisión 0,35) se ve su valor real.

## Cuándo no usarla
Para comparar dos grupos en un experimento (contrastes y tests A/B), registrar ejecuciones (MLflow) o vigilar la deriva en producción.

## Formato de salida
Tabla modelo | métrica principal (media ± desviación) | secundarias | frente a la base, y conclusión con los riesgos detectados.

## Verificación
La prueba se usó una sola vez, no hay fuga en el preprocesado y cada cifra sale de `run_analysis`.
