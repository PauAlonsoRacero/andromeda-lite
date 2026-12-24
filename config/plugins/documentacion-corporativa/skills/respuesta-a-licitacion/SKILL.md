---
name: respuesta-a-licitacion
description: "Prepara la respuesta a una licitación o pliego: extracción de requisitos obligatorios y valorables, criterios de adjudicación, matriz de cumplimiento con evidencias, decisión de presentarse o no (go/no-go), oferta técnica y económica, calendario de plazos y control final. Úsala cuando pidan analizar un pliego, responder a una licitación o concurso, preparar una oferta pública o una matriz de cumplimiento."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Respuesta a licitaciones y pliegos"
  andromeda-triggers: "licitación pliego pliego de prescripciones técnicas pliego de cláusulas administrativas concurso público criterios de adjudicación matriz de cumplimiento oferta técnica solvencia técnica go no-go rfp rfq tender bid licitació plec"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "commercial/skills/rfp-responder"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Una oferta pública se pierde por incumplir un requisito formal: se trabaja con lista de comprobación. Los pliegos y la documentación de la empresa se leen en local con `read_file`; los precios no salen del equipo.

1. **Extracción**: plazos, forma y lugar de presentación, solvencia exigida, requisitos obligatorios (excluyentes) y valorables, y criterios de adjudicación con su ponderación (juicio de valor y fórmulas).
2. **Go/no-go**: encaje con lo que se sabe hacer, requisitos que no se cumplen, competencia, margen, capacidad del equipo y plazo; decisión con motivos, tomada por quien tiene autoridad.
3. **Matriz de cumplimiento**: por requisito, cumple, cumple parcialmente o no cumple, evidencia (certificado, referencia, CV) y responsable.
4. **Oferta técnica**: sigue el orden del pliego, responde a cada criterio valorable con hechos y evidencias, sin generalidades.
5. **Oferta económica**: según la fórmula del pliego y con los costes verificados; compara con el precio de salida.
6. **Documentación administrativa**: lista con caducidad de cada certificado.
7. **Calendario inverso** hasta la entrega y revisión final por una persona que no la redactó.

## Ejemplo
Pliego de soporte TIC, 60 puntos de oferta técnica y 40 de precio. Requisito obligatorio: certificación ISO 27001; cumple, certificado hasta 11/2026 (anexo 3). Hueco: referencia de cliente público de más de 100 puestos; responsable: dirección comercial, plazo: 5 días.

## Cuándo no usarla
Para una oferta a un cliente privado sin pliego (propuesta comercial) o una revisión jurídica del contrato.

## Formato de salida
Tabla de requisitos, matriz de cumplimiento, índice de la oferta y calendario inverso con responsables.

## Verificación
Todos los requisitos obligatorios están cubiertos con evidencia vigente, el índice sigue el pliego y la entrega se revisó antes del plazo.
