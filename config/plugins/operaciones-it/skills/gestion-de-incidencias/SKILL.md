---
name: gestion-de-incidencias
description: "Gestiona una incidencia de servicio TI según ITIL: registro, categoría, prioridad por impacto y urgencia, asignación y escalado, comunicación a los usuarios, solución o workaround, cierre con confirmación y enlace a problema o cambio. Úsala cuando pidan clasificar o priorizar un ticket, definir el escalado del service desk o redactar la comunicación de una incidencia en curso."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Gestión de incidencias (service desk)"
  andromeda-triggers: "service desk mesa de ayuda ticket de incidencia prioridad p1 p2 p3 impacto y urgencia escalado funcional escalado jerárquico itil incidencia de servicio registro de incidencias workaround cierre de la incidencia comunicación de incidencia incident management helpdesk gestió d'incidències"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Proceso de service desk con trazabilidad: cada paso queda registrado en el ticket. Los datos de usuarios se tratan en local y solo lo necesario.

1. **Registro**: quién, qué servicio, síntomas, desde cuándo, canal y número de usuarios afectados.
2. **Categoría y servicio** del catálogo; busca si ya existe una incidencia o un error conocido.
3. **Prioridad = impacto por urgencia**: P1 servicio crítico caído o muchos usuarios sin trabajo; P2 degradación grave o un grupo afectado; P3 un usuario con alternativa; P4 consulta.
4. **Asignación y escalado**: primer nivel, segundo nivel, proveedor; escalado funcional al llegar al 50 % del plazo y jerárquico al incumplirlo.
5. **Comunicación**: aviso inicial, actualizaciones con hora fija (P1 cada 30 minutos) y aviso de resolución.
6. **Resolución**: solución definitiva o workaround; si es workaround, abre un problema.
7. **Cierre**: confirmación del usuario, causa y categoría correctas; si hay cambio, enlázalo.

## Ejemplo
«El correo no entra a 40 usuarios de Contabilidad»: impacto alto, urgencia alta, P2 (hay webmail); asignar a mensajería, aviso a Contabilidad cada hora, workaround: acceso por webmail, abrir problema si se repite.

## Cuándo no usarla
Para una caída grave en producción que hay que diagnosticar ahora, un ataque o un cambio planificado.

## Formato de salida
Ficha del ticket (id, servicio, impacto, urgencia, prioridad, responsable, plazo, escalado) y el texto de la comunicación.

## Verificación
La prioridad sale de impacto y urgencia, el plazo de respuesta y resolución está indicado y el cierre tiene confirmación y causa.
