---
name: ens-cumplimiento
description: "Orienta la adecuación al Esquema Nacional de Seguridad (ENS, Real Decreto 311/2022): valorar el sistema por dimensiones (C, I, T, A, D), categoría, medidas del Anexo II (org, op, mp), declaración de aplicabilidad, roles, análisis de riesgos y conformidad. Úsala cuando pidan adecuar al ENS un sistema o un proveedor del sector público, o saber qué exige su certificación."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file create_document"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Esquema Nacional de Seguridad (ENS)"
  andromeda-triggers: "ens esquema nacional de seguridad real decreto 311/2022 categoría del sistema declaración de aplicabilidad anexo ii ccn-stic ccn pilar sector público adecuación al ens auditoría del ens esquema nacional de seguretat"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Orientativo: la adecuación la aprueban los responsables designados. Toma las guías CCN-STIC como referencia (por ejemplo, la 803 para valorar y la 804 para implantar medidas).

1. **Ámbito**: sistemas de las administraciones públicas y de los proveedores privados que les prestan servicios. Delimita qué sistema y qué servicios entran.
2. **Roles** separados: responsable de la información, del servicio, de la seguridad y del sistema; política de seguridad aprobada.
3. **Valoración**: para la información y los servicios, nivel BAJO, MEDIO o ALTO en cada dimensión: confidencialidad [C], integridad [I], trazabilidad [T], autenticidad [A] y disponibilidad [D], según el perjuicio si fallan.
4. **Categoría** del sistema = el nivel más alto de cualquier dimensión: BÁSICA, MEDIA o ALTA.
5. **Medidas del Anexo II** según dimensiones y categoría, en tres marcos: organizativo [org] (política, normativa, procedimientos, autorización), operacional [op] (planificación, control de acceso, explotación, servicios externos, continuidad, monitorización) y de protección [mp] (instalaciones, personal, equipos, comunicaciones, soportes, aplicaciones, información y servicios), con los refuerzos que toquen.
6. **Análisis de riesgos**, más formal cuanto mayor es la categoría (p. ej. con PILAR), y justificación de las medidas compensatorias.
7. **Declaración de aplicabilidad**: cada medida → aplica / no aplica (por qué) / compensatoria, con estado y evidencia.
8. **Conformidad**: BÁSICA, autoevaluación; MEDIA y ALTA, auditoría de certificación; revisión periódica (al menos cada dos años) o tras cambios importantes.
9. Entrega la tabla o el documento con `write_file` o `create_document`; si hay documentación previa, léela con `read_file`.

## Ejemplo
Cita previa de un ayuntamiento: C medio (datos personales), I medio, T medio, A medio, D bajo → categoría MEDIA → auditoría de certificación y medidas de nivel medio, como autenticación reforzada en los accesos remotos.

## Cuándo no usarla
Para la protección de datos personales en sí (RGPD y LOPDGDD) o un SGSI ISO 27001 sin requisito de ENS.

## Formato de salida
Tabla de valoración por dimensión, categoría resultante y declaración de aplicabilidad medida | aplica | estado | evidencia.

## Verificación
La categoría coincide con el nivel máximo de las dimensiones y cada medida aplicable tiene responsable y evidencia.
