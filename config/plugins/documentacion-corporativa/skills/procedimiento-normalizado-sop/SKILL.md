---
name: procedimiento-normalizado-sop
description: "Redacta o depura procedimientos normalizados de trabajo (SOP) e instrucciones de trabajo: objetivo y alcance, roles y responsables, requisitos previos, pasos con resultado verificable, excepciones y retroceso, registros que genera, control de versiones, propietario y caducidad. Úsala cuando pidan escribir un SOP, un procedimiento normalizado o una instrucción de trabajo, o revisar uno existente."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Procedimiento normalizado (SOP)"
  andromeda-triggers: "sop procedimiento normalizado procedimientos normalizados de trabajo instrucción de trabajo procedimiento documentado responsable del procedimiento control de versiones caducidad del documento manual de procedimientos procedimiento interno iso 9001 standard operating procedure work instruction procediment normalitzat"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "business-operations/skills/knowledge-ops"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Procedimiento que otra persona pueda seguir sin preguntar. Se redacta en local; cada versión tiene propietario y aprobación.

1. **Cabecera**: código, título, versión, fecha, propietario, aprobador y próxima revisión.
2. **Objetivo y alcance**: para qué existe y a quién y qué cubre (y qué no).
3. **Roles**: tabla RACI con nombres de puesto, no de persona.
4. **Requisitos previos**: accesos, herramientas, autorizaciones y entradas.
5. **Pasos**: numerados, un verbo por paso, con quién lo hace, cuánto tarda, el resultado observable que confirma que está bien y qué hacer si falla.
6. **Excepciones y retroceso**: casos que se salen del flujo y cómo deshacer.
7. **Registros**: qué evidencia deja cada ejecución y dónde se guarda.
8. **Control de cambios**: historial de versiones con motivo y quién aprobó.
9. Prueba el procedimiento con alguien que no lo escribió y corrige lo que no entienda.
10. Publica solo la versión aprobada y retira la anterior para que no circulen dos copias.

## Ejemplo
SOP-IT-012 «Alta de usuario»: propietario: jefe de sistemas; paso 3: «Crea la cuenta con la plantilla del puesto» (resultado: aparece en el directorio con el grupo asignado; si falla, avisar al segundo nivel); registro: ticket de alta cerrado; revisión anual.

## Cuándo no usarla
Para una guía técnica de operación de un servicio (runbook), una política o la documentación de un software.

## Formato de salida
Documento con cabecera, tabla RACI, pasos numerados con resultado esperado y tabla de versiones.

## Verificación
Todo paso tiene resultado comprobable, hay propietario y fecha de revisión y alguien ajeno lo ha seguido sin ayuda.
