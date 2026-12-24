---
name: acta-formal-de-reunion
description: "Redacta el acta formal de una reunión, comité o junta: cabecera de la sesión, asistentes y ausentes, orden del día, resumen de lo deliberado, acuerdos adoptados, acciones con responsable y fecha, y aprobación en la siguiente sesión. Úsala cuando pidan un acta de reunión formal, un acta de comité o de junta, o registrar acuerdos y responsables de una sesión."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Acta formal de reunión o comité"
  andromeda-triggers: "acta de reunión acta formal acta del comité acta de junta orden del día asistentes y ausentes acuerdos adoptados quórum aprobación del acta responsable y fecha de cada acción minutas formales meeting minutes formal acta de la reunió comité"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Documento de referencia y prueba de lo acordado: neutral, breve y sin transcripción literal. Los datos de la reunión se tratan en local y se distribuyen solo a los convocados.

1. **Cabecera**: órgano o reunión, fecha, hora de inicio y fin, lugar o canal, presidente y secretario.
2. **Asistentes y ausentes** con cargo, y si hay quórum cuando el reglamento lo exige.
3. **Orden del día** tal como se convocó; indica los puntos añadidos.
4. **Desarrollo por punto**: resumen de lo tratado en dos o tres líneas con las posturas relevantes, sin opiniones del redactor.
5. **Acuerdos**: redactados en forma de decisión («Se aprueba…»), con el resultado de la votación si la hubo.
6. **Acciones**: tabla con acción, responsable, fecha límite y estado.
7. **Próxima reunión** y documentos que se anexan.
8. **Aprobación**: el acta se circula para comentarios y se aprueba en la siguiente sesión; las correcciones quedan anotadas.
9. **Distribución**: solo a los convocados y a quien deba ejecutar acciones; el original firmado se archiva.

## Ejemplo
Comité de seguridad, 14/03, 10:00 a 11:10. Punto 2: se aprueba el calendario de pruebas de recuperación (5 votos a favor, 0 en contra). Acción: A. Pérez publicará el plan antes del 31/03. Acta pendiente de aprobación en la sesión del 11/04.

## Cuándo no usarla
Para un resumen informal de una llamada (resumen de reunión), un informe ejecutivo o una transcripción literal.

## Formato de salida
Acta numerada con cabecera, asistentes, puntos, acuerdos y tabla de acciones, lista para firmar.

## Verificación
Cada acuerdo se entiende sin haber estado, cada acción tiene responsable y fecha y consta quién la redactó y cuándo se aprobó.
