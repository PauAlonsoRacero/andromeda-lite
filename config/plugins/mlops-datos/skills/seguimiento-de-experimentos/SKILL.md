---
name: seguimiento-de-experimentos
description: "Organiza el seguimiento de experimentos de ML con MLflow en local: un experimento por pregunta, ejecuciones con parámetros, métricas, artefactos, versión de datos y commit, línea base, comparación honesta de ejecuciones y promoción con alias. Úsala cuando pidan registrar experimentos, usar MLflow para entrenar, comparar ejecuciones de entrenamiento o reproducir un resultado."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file edit_file run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Seguimiento de experimentos (MLflow)"
  andromeda-triggers: "mlflow experiment tracking seguimiento de experimentos registrar experimentos ejecuciones comparar ejecuciones hiperparámetros autolog mlflow ui reproducir entrenamiento runs wandb seguiment d'experiments"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Todo en local: mlflow ui o mlflow server con almacén en archivos o SQLite dentro del proyecto; nada sale del equipo.

Entorno de empresa: entornos separados (desarrollo, preproducción, producción), paso a producción aprobado por alguien distinto de quien entrena y registro de datos, versión y métricas como evidencia.

1. **Un experimento por pregunta** («¿mejora el modelo con variables de calendario?»), no por fecha ni por persona.
2. **Cada ejecución registra**: parámetros (hiperparámetros y semilla), métricas (las mismas en todas, de validación y de prueba), artefactos (modelo, matriz de confusión, importancias), versión o hash de los datos, commit del código y entorno (requirements).
3. **Nombres y etiquetas**: nombre de ejecución descriptivo y etiquetas (autor; tipo: base, ajuste, ablación).
4. **Autolog** si la librería lo soporta (scikit-learn, XGBoost, LightGBM, PyTorch Lightning); añade a mano lo que no captura (datos y commit).
5. **Línea base primero**: un modelo trivial o el actual, registrado, para que cada mejora se compare con algo.
6. **Comparar**: misma partición y misma métrica; ordena por la métrica de validación, nunca por la de prueba; mira la varianza entre semillas antes de celebrar una mejora pequeña.
7. **Promoción**: el ganador se registra con versión y alias (candidato, producción); la decide una persona con la evaluación delante.
8. Lanza el entrenamiento con `run_command` y comprueba que la ejecución aparece con todo lo del punto 2.

## Ejemplo
Experimento «calendario-demanda»: base sin calendario MAE 12,4; con calendario MAE 11,1 ± 0,3 (3 semillas) → mejora consistente; se registra como versión 4 con alias candidato.

## Cuándo no usarla
Para servir el modelo y vigilar la deriva (despliegue de modelo de ML) o para elegir métricas y particiones (evaluación de modelos).

## Formato de salida
Código de registro listo para pegar y tabla ejecución | parámetros clave | métrica de validación | notas.

## Verificación
Cada ejecución tiene datos, commit y semilla; las comparaciones usan la misma partición y la métrica de validación.
