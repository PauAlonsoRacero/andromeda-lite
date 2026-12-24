---
name: diseno-esquema-bd
description: "Diseña o revisa el esquema de una base de datos relacional: entidades, relaciones, normalización hasta 3FN, claves, restricciones e índices, el DDL en SQL y un plan de migración seguro. Úsala cuando pidan un modelo de datos, un diagrama entidad-relación, crear las tablas de una aplicación o migrar un esquema."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file find_files write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Diseño de esquema de base de datos"
  andromeda-triggers: "esquema database schema modelo de datos migrar esquema entidad relación entidad-relación diagrama er erd diseñar tablas diseña las tablas normalización normalizar 3fn tercera forma normal claves foráneas foreign keys ddl create table data model entity relationship disseny de base de dades"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "engineering/skills/database-schema-designer"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Diseña paso a paso; pregunta el motor si no se dice (por defecto PostgreSQL; SQLite para apps locales).

1. **Entidades**: sustantivos del requisito → tablas en plural y snake_case; atributos con tipo.
2. **Relaciones**: 1:N → clave foránea en el lado N; N:M → tabla puente con clave primaria compuesta; 1:1 → FK única.
3. **Normaliza a 3FN**: sin grupos repetidos, sin dependencias parciales ni transitivas. Desnormaliza solo con un motivo medido.
4. **Transversal**: clave primaria (`bigint generated always as identity` o UUID), `created_at` y `updated_at`, `NOT NULL` por defecto, `CHECK` de rangos, `UNIQUE` de negocio (email), índice en cada FK, borrado lógico solo si hace falta auditoría.
5. **Entrega** el DDL y un diagrama Mermaid `erDiagram`.
6. **Migración** sobre un esquema existente (léelo antes con `read_file`): primero cambios aditivos (columna nullable → rellenar → `NOT NULL`); nunca renombrar y borrar en el mismo paso; cada paso con su vuelta atrás.

## Ejemplo
Requisito: «clientes que hacen reservas de salas».
```sql
CREATE TABLE clientes (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, email text NOT NULL UNIQUE,
  created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE salas (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, nombre text NOT NULL UNIQUE,
  aforo int NOT NULL CHECK (aforo > 0));
CREATE TABLE reservas (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  cliente_id bigint NOT NULL REFERENCES clientes(id), sala_id bigint NOT NULL REFERENCES salas(id),
  inicio timestamptz NOT NULL, fin timestamptz NOT NULL, CHECK (fin > inicio));
CREATE INDEX ON reservas (cliente_id); CREATE INDEX ON reservas (sala_id, inicio);
```

## Cuándo no usarla
Si piden acelerar una consulta concreta (sql-optimization) o diseñar endpoints (api-design).

## Formato de salida
Tabla de entidades y relaciones, DDL, diagrama Mermaid y, si aplica, la migración por pasos con su vuelta atrás.

## Verificación
Cada FK tiene índice; cada tabla tiene clave primaria; el DDL no repite datos que dependan de otra tabla.
