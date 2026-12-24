---
name: cortes-verticales
description: "Convierte un plan, una especificación o la conversación en tickets de corte vertical (cada uno atraviesa todas las capas y se puede demostrar solo) con sus dependencias de bloqueo explícitas, los valida con la persona y los deja como archivos de ticket o listos para el gestor de incidencias. Úsala cuando pidan dividir un trabajo en tickets, issues con dependencias o cortes verticales."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file read_document find_files search_files write_file update_plan skill_resource"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Tickets en cortes verticales"
  andromeda-triggers: "dividir en tickets tickets issues con dependencias cortes verticales corte vertical tracer bullet bala trazadora bloqueado por dependencias de bloqueo vertical slices break into tickets blocking issues tiquets talls verticals crear los tickets del proyecto"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "mattpocock/skills"
  upstream-path: "skills/engineering/to-tickets"
  upstream-commit: "4cf254eb8ad1036500595515332f8b3030c25cce"
  upstream-license: "MIT"
  upstream-author: "Matt Pocock"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Objetivo: tickets que se puedan empezar en orden, cada uno demostrable por sí mismo y del tamaño de una sesión de trabajo.

1. **Contexto**: parte de lo hablado. Si te pasan una especificación o un documento, léelo entero con `read_file` o `read_document`. Usa el vocabulario del glosario del proyecto si existe.
2. **Explora el código** (opcional) con `find_files` y `search_files` para ver qué ya existe y si conviene un **prefactor**: «haz fácil el cambio y luego haz el cambio fácil». El prefactor va primero.
3. **Corta en vertical**: cada ticket recorre todas las capas (datos, lógica, interfaz, tests) de un camino estrecho pero completo. Nada de «ticket del backend» y «ticket del frontend». Cada uno cabe en una sesión con contexto limpio.
4. **Dependencias**: para cada ticket, qué otros deben acabar antes. Sin bloqueos → se puede empezar ya. Los cambios masivos mecánicos (renombrar una columna usada en todas partes) no se fuerzan en vertical: van en expandir–migrar–contraer (ver `references/plantilla-ticket.md`).
5. **Valida con la persona**: lista numerada con título, bloqueado por y qué entrega. Pregunta si el tamaño es el adecuado, si las dependencias son reales y si hay que unir o partir alguno. Itera hasta que lo apruebe.
6. **Publica**: en local, un archivo por ticket con `write_file` en la carpeta que diga la persona (por ejemplo tickets/NN-titulo.md), en orden de dependencias; o el texto listo para pegar en su gestor. Refleja el orden en `update_plan`.

## Ejemplo
«Exportar facturas a CSV»: 01 prefactor (extraer el cálculo de totales, sin bloqueos) · 02 exportar una factura con columnas básicas de punta a punta (bloqueado por 01) · 03 exportar un rango de fechas (02) · 04 opciones de separador y codificación (02). 03 y 04 pueden ir en paralelo.

## Versión compacta
Parte el trabajo en tickets que funcionen de punta a punta, cada uno pequeño y demostrable. Di para cada uno qué otros lo bloquean. Enseña la lista y ajústala con la persona antes de escribir los archivos.

## Ampliación
- Trabaja la «frontera»: los tickets cuyos bloqueos ya están hechos. En una cadena lineal, de arriba abajo.
- Si un ticket necesita una decisión de diseño sin tomar, sácala como ticket de decisión aparte.
- Evita rutas de archivo y fragmentos de código en los tickets: caducan. Excepción: un tipo o un esquema que fija una decisión.

## Cuándo no usarla
Para escribir el plan paso a paso de una sola tarea (plan-de-implementacion), escribir la especificación funcional (especificacion-producto) o priorizar el backlog (priorizacion).

## Formato de salida
Lista aprobada de tickets (número, título, bloqueado por, qué entrega, criterios de aceptación) y los archivos creados.

## Verificación
Cada ticket es demostrable solo, sus bloqueos son reales, no hay ciclos y la persona aprobó la división.
