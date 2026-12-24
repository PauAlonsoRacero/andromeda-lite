---
name: sgsi-iso27001
description: "Planifica y mantiene un Sistema de Gestión de Seguridad de la Información (SGSI) según ISO/IEC 27001:2022: contexto y alcance, riesgos, Declaración de Aplicabilidad con los controles del Anexo A, revisión por la dirección y preparación de la certificación. Úsala cuando pidan montar, revisar o preparar la certificación de un SGSI, una Declaración de Aplicabilidad o los controles del Anexo A."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "SGSI e ISO 27001"
  andromeda-triggers: "sgsi isms iso 27001 iso27001 iso 27002 declaración de aplicabilidad soa anexo a controles de seguridad certificación 27001 revisión por la dirección alcance del sgsi sistema de gestión de seguridad de la información information security management system statement of applicability sistema de gestió de seguretat"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "ra-qm-team/skills/information-security-manager-iso27001"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Marco para el responsable de seguridad de la información; no sustituye al auditor de certificación. Los documentos de la organización se leen en local con `read_file` y no salen del equipo.

1. **Contexto y alcance**: partes interesadas, requisitos legales y contractuales, procesos, ubicaciones y exclusiones justificadas (cláusulas 4.1 a 4.3).
2. **Liderazgo**: política de seguridad aprobada por la dirección y roles con nombre y apellidos (cláusula 5).
3. **Riesgos**: metodología, criterios de aceptación, activos, tratamiento y propietario de cada riesgo (cláusula 6).
4. **Declaración de aplicabilidad**: los 93 controles del Anexo A en cuatro temas (organizativos, personas, físicos y tecnológicos); por control: aplica o no, justificación, estado y evidencia.
5. **Operación y apoyo**: competencia, concienciación, información documentada y control de cambios.
6. **Evaluación**: indicadores, auditoría interna anual y revisión por la dirección con acta (cláusulas 9.1 a 9.3).
7. **Mejora**: no conformidades y acciones correctivas con causa raíz (cláusula 10).
8. Entrega con `write_file` el plan de implantación con responsables, fechas y huecos priorizados.

## Ejemplo
Empresa de 80 personas con alcance «servicio de soporte en la nube»: A.8.13 copias de seguridad aplica, estado parcial, evidencia: informe de la última restauración; hueco: no hay prueba trimestral; responsable: jefe de sistemas; fecha: 31/03.

## Cuándo no usarla
Para bastionar un servidor concreto, para el ENS del sector público o para el RGPD.

## Formato de salida
Tabla cláusula o control | requisito | estado | evidencia | hueco | responsable | fecha, y el plan priorizado con los supuestos.

## Verificación
Cada control de la Declaración de aplicabilidad tiene justificación y evidencia o un hueco con responsable; las exclusiones del alcance están motivadas.
