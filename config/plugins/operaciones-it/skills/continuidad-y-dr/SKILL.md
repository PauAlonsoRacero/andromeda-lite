---
name: continuidad-y-dr
description: "Prepara la continuidad de negocio y la recuperación ante desastres de TI: análisis de impacto en el negocio (BIA), RTO y RPO por servicio, estrategias de recuperación, plan de DR con roles y orden de arranque, copias y réplicas, plan de pruebas y evidencias de cada prueba. Úsala cuando pidan un plan de continuidad, un BIA, definir RTO y RPO o un plan de recuperación ante desastres."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Continuidad de negocio y recuperación ante desastres"
  andromeda-triggers: "continuidad de negocio plan de continuidad bia análisis de impacto en el negocio rto rpo recuperación ante desastres plan de dr plan de recuperación prueba de recuperación iso 22301 business continuity disaster recovery recuperació davant desastres"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Plan que se puede ejecutar y probar, no un documento de estantería. Los datos de la organización se tratan en local; el plan se aprueba por la dirección.

1. **Alcance y escenarios**: sede inaccesible, fallo del CPD, ransomware, caída del proveedor de nube, pérdida de personal clave.
2. **BIA**: procesos críticos, impacto por hora de parada (económico, legal, reputación), dependencias y periodo máximo tolerable.
3. **Objetivos**: RTO (tiempo máximo de recuperación) y RPO (pérdida máxima de datos) por servicio, aprobados por su propietario.
4. **Estrategia**: copias con regla 3-2-1 y una inmutable, réplica, sitio alternativo, trabajo remoto, alternativas manuales.
5. **Plan de DR**: activación (quién declara el desastre), equipo con suplentes, orden de recuperación por dependencias, comunicaciones y contactos.
6. **Pruebas**: de mesa, de restauración y de conmutación, con calendario anual, resultado y acciones.
7. **Mantenimiento**: revisión tras cambios, auditoría y formación.

## Ejemplo
ERP: BIA con pérdida de 8.000 euros por hora; RTO 4 horas y RPO 15 minutos; réplica síncrona con copia inmutable; prueba de restauración trimestral; hueco: la base de datos tarda 6 horas, se propone réplica en caliente.

## Cuándo no usarla
Para una restauración en curso o una copia puntual de un servidor.

## Formato de salida
Tabla servicio | impacto | RTO | RPO | estrategia | responsable, runbook de activación y calendario de pruebas.

## Verificación
Cada RTO y RPO está aprobado por el propietario, el último resultado de prueba cumple o tiene acción y los contactos están al día.
