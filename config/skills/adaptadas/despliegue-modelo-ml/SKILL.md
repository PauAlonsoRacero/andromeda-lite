---
name: despliegue-modelo-ml
description: "Lleva un modelo de ML a producción de forma reproducible: artefacto versionado con datos y código, API de inferencia con validación de entrada, contenedor, pruebas de latencia, liberación gradual y vigilancia de deriva (drift) con criterios de reentrenamiento. Úsala cuando pidan servir un modelo, MLOps, un endpoint de inferencia o vigilar la degradación de un modelo."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file find_files write_file run_command run_analysis"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Despliegue de modelo de ML"
  andromeda-triggers: "mlops servir modelo serving inferencia endpoint de inferencia model registry registro de modelos mlflow drift deriva data drift reentrenar reentrenamiento canary shadow bentoml onnx monitorizar modelo model deployment model monitoring"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering-team/skills/senior-ml-engineer"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Sigue la lista en orden y marca cada punto como hecho, pendiente o no aplica.

1. **Reproducible**: artefacto con hash, versión de datos, commit del código, dependencias fijadas y métricas offline guardadas (MLflow si el proyecto ya lo usa).
2. **API de inferencia** (FastAPI u otra ya presente): esquema de entrada validado (pydantic), `/health`, `/predict`, versión del modelo en cada respuesta y modelo cargado una sola vez al arrancar.
3. **Contenedor**: imagen slim, usuario no root, modelo copiado o montado en solo lectura, healthcheck.
4. **Pruebas antes de liberar** (`run_command`): test de contrato de la API; comparación con el modelo actual sobre un conjunto fijo; latencia p95 con el objetivo acordado; carga ligera.
5. **Liberación gradual**: sombra (shadow) → canario 5–10 % → 100 %, con vuelta atrás a la versión anterior en un paso.
6. **Vigilancia**: latencia y errores; deriva de entradas con PSI (> 0,2 significativa, 0,1–0,2 vigilar) calculado con `run_analysis`; distribución de predicciones; métrica real cuando lleguen etiquetas.
7. **Reentrenar por umbral** (deriva o caída de métrica), no por calendario a ciegas; el modelo nuevo vuelve al punto 4.

## Ejemplo
| Punto | Estado | Evidencia |
|---|---|---|
| Artefacto versionado | hecho | `models/churn-1.3.onnx` sha256 9f2c… |
| /predict valida entrada | pendiente | falta esquema para `edad` negativa |
| PSI semanal | hecho | `edad` 0,08 · `plan` 0,23 → vigilar `plan` |

## Cuándo no usarla
Si piden entrenar o elegir el modelo (análisis de datos) o desplegar una web normal (checklist de despliegue).

## Formato de salida
Tabla punto | estado | evidencia, y las 3 acciones siguientes por orden.

## Verificación
Cada «hecho» tiene evidencia (archivo, comando o métrica); los umbrales de latencia y deriva están acordados por escrito.
