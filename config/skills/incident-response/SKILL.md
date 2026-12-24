---
name: incident-response
description: 'Diagnosticar una caída de servicio, un error en producción o un comportamiento inesperado del sistema en tiempo real. Úsala cuando haya una caída o un incidente en producción / use when handling an incident.'
license: MIT
metadata:
  andromeda-triggers: caído caída incidente producción 500 error outage down alerta urgente outage production down incident urgent alert not responding
  andromeda-specialists: it-ops, verifier
  andromeda-display-name: Incident Response
---
Ante un incidente, en este orden:

1. **Contener**: ¿hay que revertir el último despliegue, desactivar una función, quitar tráfico o escalar recursos ya? Primero parar el daño; la causa raíz después.
2. **Delimitar el impacto**: qué falla, a quién afecta, desde cuándo y si empeora. Una cifra vale más que un adjetivo («el 30 % de los pagos da 500 desde las 10:42»).
3. **Diagnosticar con evidencia**: qué cambió justo antes (despliegue, configuración, tráfico, dependencia externa, certificado caducado, disco lleno). Pide logs y métricas concretas; si tienes acceso, léelos con `read_file` o `search_files`. No adivines.
4. **Comunicar**: un resumen de una frase del estado, apto para quien pregunte «¿qué está pasando?», y la hora de la próxima actualización.
5. **Cerrar**: confirma la recuperación con la misma métrica que mostró el fallo. Después, un postmortem sin culpables.

Sé directo sobre la severidad. No minimices un incidente en curso ni lo dramatices si es menor. Toda acción destructiva o irreversible se propone y espera confirmación.

## Ejemplo
API con 500 desde las 10:42; despliegue a las 10:40 → revertir (contención); errores a cero a las 10:51; causa: migración que bloqueó una tabla; acción: migraciones en dos pasos.

## Versión compacta
Primero contén el daño (revertir, desactivar, quitar tráfico). Después: qué falla, a quién y desde cuándo; qué cambió justo antes; un mensaje de estado de una frase. No hagas nada destructivo sin confirmación.

## Ampliación
- Asigna papeles aunque sea un equipo pequeño: quien manda, quien investiga, quien comunica.
- Lleva una línea de tiempo con horas exactas mientras ocurre; el postmortem saldrá de ahí.
- Si la causa es externa (proveedor, DNS), documenta el plan B que habría evitado la caída.
- Severidad por impacto en usuarios y datos, no por lo difícil que sea arreglarlo.

## Cuándo no usarla
Si no hay un incidente en curso (para el análisis posterior, postmortem-sin-culpables), si hay indicios de ataque (respuesta-incidente-seguridad) o si es un ticket de servicio que clasificar (gestion-de-incidencias).

## Formato de salida
Estado, impacto, mitigación inmediata, causa probable y siguientes pasos, en ese orden.

## Verificación
Separa lo observado de lo supuesto y no propongas acciones destructivas sin confirmación.
