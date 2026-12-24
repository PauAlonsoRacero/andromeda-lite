---
name: acuerdos-de-servicio-sla
description: "Redacta y revisa acuerdos de nivel de servicio: catálogo de servicios, SLA con el cliente, OLA entre equipos internos y contratos de soporte con proveedores, con métricas medibles, horarios, tiempos de respuesta y resolución por prioridad, exclusiones, informes y penalizaciones. Úsala cuando pidan un SLA, un OLA, un catálogo de servicios o definir tiempos de respuesta y resolución para clientes o proveedores."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "SLA, OLA y catálogo de servicios"
  andromeda-triggers: "sla ola acuerdo de nivel de servicio acuerdo de nivel operativo catálogo de servicios tiempo de respuesta tiempo de resolución penalizaciones créditos de servicio disponibilidad contratada horario de servicio cliente contrato de soporte service level agreement operational level agreement service catalog nivell de servei"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Acuerdo medible y revisable; los valores se proponen como supuestos hasta que los valide el propietario del servicio y el cliente. Borradores en local.

1. **Servicio**: descripción, usuarios, propietario y entrega de valor.
2. **Horario y soporte**: ventanas de servicio, de soporte y mantenimiento programado.
3. **Métricas**: disponibilidad (con fórmula y periodo), tiempo de respuesta y de resolución por prioridad P1 a P4, medición y fuente de los datos.
4. **Responsabilidades**: del proveedor y del cliente; OLA con los equipos internos que sostienen el servicio y contratos de soporte (UC) con terceros alineados con los plazos.
5. **Exclusiones**: fuerza mayor, mantenimientos avisados, causas del cliente.
6. **Informes y revisión**: informe mensual, reunión trimestral y proceso de mejora.
7. **Incumplimiento**: créditos o penalizaciones proporcionados y un máximo.
8. **Catálogo**: lista de servicios con SLA, coste y solicitud.

## Ejemplo
Servicio de correo: disponibilidad 99,5 % mensual en horario 24x7 sin contar mantenimientos avisados 48 horas antes; P1 respuesta 30 minutos y resolución 4 horas; crédito del 5 % de la cuota si baja del 99 %; informe el día 5.

## Cuándo no usarla
Para objetivos internos de fiabilidad y alertas (SLO y alertas) o para revisar cláusulas legales.

## Formato de salida
Documento con secciones numeradas, tabla de prioridades (respuesta | resolución | horario) y tabla del catálogo.

## Verificación
Cada métrica tiene fórmula, periodo y fuente, las exclusiones están acotadas y los valores supuestos están marcados para validar.
