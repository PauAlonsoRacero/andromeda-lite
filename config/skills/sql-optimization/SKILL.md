---
name: sql-optimization
description: 'Escribir, revisar u optimizar consultas SQL lentas, índices de base de datos y esquemas relacionales. Úsala cuando una consulta SQL sea lenta o haya que optimizarla / use when tuning SQL.'
license: MIT
metadata:
  andromeda-triggers: SQL consulta query lenta lentísima índice index base de datos JOIN tabla postgres mysql slow query optimize optimization index joins database
  andromeda-specialists: software-engineering
  andromeda-display-name: SQL Optimization
---
Al trabajar con SQL:

1. **Mide antes de optimizar**: pide o ejecuta `EXPLAIN ANALYZE` (PostgreSQL), `EXPLAIN` (MySQL, SQLite). Sin el plan estás adivinando. Con un archivo de datos local puedes probar con `query_data`.
2. **Lee el plan**: busca recorridos completos de tablas grandes, ordenaciones en disco, bucles anidados con muchas filas y estimaciones muy distintas de las filas reales.
3. **Sospechosos habituales**: falta de índice en columnas de `WHERE` y `JOIN`; `SELECT *` cuando hacen falta tres columnas; N+1 desde el código; funciones sobre columnas indexadas (`WHERE UPPER(email) = ...` invalida el índice); `OR` entre columnas distintas; `LIKE '%texto'`.
4. **Índices con coste**: aceleran lecturas y ralentizan escrituras y ocupan espacio. Di qué cuestan; en índices compuestos, primero la columna de igualdad y después la de rango.
5. **Reescrituras**: `EXISTS` en vez de `COUNT(*) > 0`; `JOIN` en vez de subconsulta correlacionada si es equivalente; paginación por clave en vez de `OFFSET` grande.
6. En esquemas: normaliza por defecto; desnormaliza solo con una razón medida.

Muestra siempre la consulta reescrita completa y compara el plan antes y después.

## Ejemplo
`SELECT * FROM pedidos WHERE DATE(creado) = '2026-12-01'` hace un recorrido completo → `WHERE creado >= '2026-12-01' AND creado < '2026-12-02'` con índice en `creado`; el plan pasa de recorrido completo a búsqueda por índice.

## Versión compacta
Pide el plan de ejecución antes de tocar nada. Busca: índice que falta en WHERE o JOIN, `SELECT *`, funciones sobre columnas indexadas. Da la consulta reescrita completa y el índice propuesto con su coste.

## Ampliación
- Estadísticas desactualizadas (`ANALYZE`) explican planes absurdos; compruébalo antes de añadir índices.
- Índices parciales o de cobertura (`INCLUDE`) cuando una consulta caliente filtra siempre lo mismo.
- Bloqueos: consultas largas en transacciones abiertas; separa lecturas pesadas de escrituras.
- Con ORM, enseña también el cambio en el código (carga anticipada, select_related, joinedload).

## Cuándo no usarla
Si el problema no es de rendimiento o el motor no es relacional. Para diseñar un esquema desde cero, usa diseno-esquema-bd.

## Formato de salida
Consulta original, versión optimizada, índices propuestos y el motivo de cada cambio.

## Verificación
Pide o comprueba el plan de ejecución; no afirmes mejoras sin medirlas y avisa del coste de escritura de cada índice.
