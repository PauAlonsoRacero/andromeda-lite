---
name: pipeline-de-datos
description: "Diseña o depura pipelines de datos ETL o ELT: lote o streaming, idempotencia y reprocesado, capas, particionado, Parquet, orquestación (Airflow, cron), contratos y controles de calidad de datos (nulos, duplicados, frescura, rangos). Úsala cuando pidan diseñar una ingesta o un pipeline de datos, o cuando un DAG o un job de Spark falle o deje datos erróneos."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file edit_file run_command query_data"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Pipelines de datos (ETL/ELT)"
  andromeda-triggers: "etl elt ingesta ingesta de datos airflow dag spark pyspark kafka dbt data lake lakehouse parquet orquestación calidad de datos data quality data engineering big data hadoop idempotente canalització de dades"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering-team/skills/senior-data-engineer"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
1. **Lote o streaming**: ¿hace falta el dato en segundos? Si no, lote (más barato y fácil de reprocesar). Streaming → Kafka con Spark Structured Streaming o Flink; lote pequeño → SQL, dbt o pandas; grande → Spark.

Entorno de empresa: entornos separados (desarrollo, preproducción, producción), paso a producción aprobado por alguien distinto de quien entrena y registro de datos, versión y métricas como evidencia.

2. **Capas**: bruto (inmutable, tal como llega) → limpio (tipos, deduplicado) → servido (agregados para consumo). El bruto nunca se pisa.
3. **Idempotencia**: cada ejecución procesa una partición (p. ej. una fecha) y la REEMPLAZA entera; repetirla da el mismo resultado. Reprocesar = relanzar esas particiones.
4. **Formato y particiones**: Parquet comprimido, partición por fecha de evento y sin millones de archivos pequeños.
5. **Contrato de datos**: esquema (nombre, tipo, nulos permitidos), clave única, frescura esperada y versión; un cambio incompatible falla a la entrada, no tres pasos después.
6. **Calidad** en cada capa: completitud (nulos, también los disfrazados como «N/A», cadena vacía o 0), unicidad de la clave, validez (rangos, categorías), tipos coherentes y frescura. Compruébala con `query_data` sobre una muestra; un fallo crítico detiene la publicación.
7. **Orquestación**: tareas pequeñas con dependencias, reintentos con espera y alertas; sin lógica pesada dentro del DAG.
8. **Depurar un fallo**: lee el registro de la tarea, reproduce con la partición concreta (`run_command`) y compara esquema y volumen con el día anterior.

## Ejemplo
El DAG diario duplica ventas al relanzarse: escribía en modo «añadir». Corrección: sobrescribir la partición del día y un control de unicidad del pedido antes de publicar.

## Cuándo no usarla
Para explorar un dataset una sola vez (explorar datos), una consulta SQL lenta o el CI del código.

## Formato de salida
Capas en texto, tabla de controles de calidad (control | umbral | acción) y el código o DAG propuesto.

## Verificación
Relanzar una partición no cambia el resultado, cada capa tiene controles con umbral y un fallo crítico bloquea la publicación.
