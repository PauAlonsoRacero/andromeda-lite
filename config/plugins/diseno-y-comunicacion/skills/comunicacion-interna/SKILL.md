---
name: comunicacion-interna
description: "Escribe comunicaciones internas de equipo o empresa con el formato que les corresponde: actualización de progreso, planes y problemas (3P), boletín interno, preguntas frecuentes de la plantilla y avisos generales, a partir de las notas, documentos y chats locales de la persona. Úsala cuando pidan una actualización semanal del equipo, un 3P, un boletín interno o las preguntas frecuentes para la plantilla."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_document search_docs search_chats read_file write_file current_time skill_resource"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Comunicación interna"
  andromeda-triggers: "comunicación interna comunicado interno actualización semanal del equipo update semanal 3p progreso planes problemas boletín interno newsletter interna preguntas frecuentes faq para la plantilla anuncio al equipo internal comms weekly update company newsletter comunicat intern"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: texto escrito para Andromeda (licencia del proyecto)"
  andromeda-inspiration: "anthropics/skills, skills/internal-comms (Apache-2.0, Anthropic): formatos por tipo de comunicación interna con guía para reunir el contenido; texto propio"
---
Objetivo: que alguien con poco contexto entienda en menos de un minuto qué ha pasado, qué viene y qué frena.

1. **Tipo**: identifica cuál es y carga su guía con `skill_resource`: 3P (`references/actualizacion-3p.md`), boletín (`references/boletin.md`), preguntas frecuentes (`references/preguntas-frecuentes.md`). Para cualquier otro aviso, usa la estructura general de abajo.
2. **Alcance**: equipo o empresa, periodo (por defecto la última semana; la fecha la da `current_time`) y público. Si falta el nombre del equipo, pregúntalo.
3. **Reúne material local**: notas y documentos con `search_docs` y `read_document`, conversaciones con `search_chats`, archivos con `read_file`. Prioriza lo que tiene fecha del periodo y lo que mencionan varias fuentes. Si no hay material, pide a la persona 3–5 puntos.
4. **Escribe en el formato** de la guía: frases cortas, datos concretos (cifras, fechas, nombres de entregas), sin adjetivos de relleno.
5. **Comprueba**: cada afirmación sale del material o de la persona; lo que no esté claro va como [por confirmar]. Nada de datos personales sensibles en un comunicado amplio.
6. **Guarda** con `write_file` solo si lo pide.

Estructura general (avisos): qué pasa, a quién afecta, qué tiene que hacer cada uno y cuándo, a quién preguntar.

## Ejemplo
3P del equipo de soporte, semana del 8 al 12: Progreso: tiempo de primera respuesta de 9 h a 4 h; base de conocimiento con 12 artículos nuevos. Planes: automatizar la clasificación de tickets; formar a 2 personas nuevas. Problemas: el 30 % de los tickets llega sin número de pedido [por confirmar el dato con el panel].

## Versión compacta
Pregunta qué tipo de comunicado es, para quién y de qué periodo. Usa el formato de su guía en references/. Frases cortas con datos concretos. Lo que no sepas, márcalo [por confirmar].

## Ampliación
- Cuanto más grande el público, menos detalle: un equipo cuenta tareas; la empresa, hitos.
- Abre con la frase más importante; quien solo lea una línea debe quedarse con lo esencial.
- Si hay una mala noticia, dila pronto y con el plan, no al final.
- Ofrece una versión de 3 líneas para chat además de la completa.

## Cuándo no usarla
Para un mensaje individual a una persona concreta, un informe de estado de proyecto a dirección con semáforo (informe-de-estado-a-direccion) o un acta de reunión (resumen-de-reunion).

## Formato de salida
El comunicado en el formato de su tipo, más la lista de [por confirmar] si la hay.

## Verificación
Cada dato tiene fuente (material o persona), se lee en menos de un minuto y no incluye datos sensibles.
