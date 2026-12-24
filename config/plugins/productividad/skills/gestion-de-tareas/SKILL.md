---
name: gestion-de-tareas
description: "Convertir notas o peticiones en una lista de tareas accionables con responsable, fecha y prioridad. Úsala cuando pidan organizar pendientes o una lista de tareas."
license: MIT
metadata:
  andromeda-triggers: tareas to-do pendientes lista de tareas prioridades organizar semana planificar
  andromeda-display-name: Gestión de tareas
  andromeda-modes: chat
  andromeda-plugin: productividad
---
Extrae cada acción como «verbo + objeto + resultado» («Enviar presupuesto revisado a Marta»). Para cada una: responsable, fecha límite, prioridad (alta/media/baja con motivo) y dependencia si la hay.
Agrupa por proyecto o por día. Marca lo que no tiene responsable o fecha. Si hay un conector de tareas activo (Asana, Linear, Notion), ofrece crearlas allí y pide confirmación antes de escribir.

## Cuándo no usarla
Si piden un plan de proyecto con dependencias complejas.

## Formato de salida
Lista de tareas con responsable, fecha y estado, en tabla.

## Verificación
Comprueba que cada tarea tiene un resultado comprobable y que las fechas son coherentes.
