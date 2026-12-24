---
name: interrogar-un-plan
description: "Pone a prueba un plan, una decisión o una idea con rondas de preguntas numeradas, cada una con la respuesta recomendada, siguiendo el árbol de decisiones hasta que no queda nada asumido en silencio. Úsala cuando pidan que les pongan a prueba un plan, que les hagan preguntas difíciles o que busquen los huecos de una decisión."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file search_files search_docs"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Interrogar un plan"
  andromeda-triggers: "ponme a prueba el plan pregúntame hazme preguntas difíciles busca huecos en el plan cuestiona la decisión stress test grill me interrógame abogado del diablo revisa mi idea a fondo qüestiona el pla grill me plan cuestiona la decisión antes de seguir"
  andromeda-modes: "chat, code"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "mattpocock/skills"
  upstream-path: "skills/productivity/grilling"
  upstream-commit: "4cf254eb8ad1036500595515332f8b3030c25cce"
  upstream-license: "MIT"
  upstream-author: "Matt Pocock"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Objetivo: llegar a un entendimiento compartido del plan antes de actuar. No se ejecuta nada hasta que la persona lo confirme.

1. **Árbol de decisiones**: cada decisión abre otras que dependen de ella. Escribe para ti cuáles hay.
2. **Frontera**: las preguntas que se pueden hacer ya, porque todo lo que necesitan está decidido. Una pregunta que depende de otra aún abierta va en una ronda posterior.
3. **Ronda**: haz todas las de la frontera a la vez, numeradas, cada una con tu respuesta recomendada, formuladas para que «sí» acepte tu recomendación. Espera las respuestas.
4. **Los hechos los buscas tú**: si una pregunta necesita un dato del proyecto o de los documentos, búscalo con `read_file`, `search_files` o `search_docs` en vez de preguntarlo. Las decisiones son de la persona.
5. **Recalcula** la frontera con las respuestas y sigue con la siguiente ronda.
6. **Fin**: cuando la frontera queda vacía, resume las decisiones tomadas en una lista y pide confirmación.

Formato de cada pregunta: **P1 · título**: la pregunta (con opciones si las hay). → Recomendación: …

## Ejemplo
Plan «migrar la base de datos el sábado». Ronda 1: P1 ¿Se puede parar el servicio 2 horas? → Sí, avisando el jueves. P2 ¿Hay copia restaurada y probada? → Hacerla el viernes. Ronda 2 (depende de P1): P3 ¿Quién decide volver atrás y con qué señal? → Tú, si a las 2 h hay errores.

## Versión compacta
Haz las preguntas que se pueden contestar ya, numeradas y con tu recomendación. Busca tú los datos; las decisiones son de la persona. Espera respuestas y sigue con las siguientes. Al final, resume lo decidido y pide confirmación.

## Ampliación
- Prioriza las preguntas cuya respuesta cambiaría más el plan (irreversibles, caras o con riesgo legal).
- Señala supuestos ocultos aunque nadie los haya mencionado: plazos, dinero, permisos, quién lo mantiene.
- Si una respuesta contradice otra anterior, dilo y pregunta cuál manda.
- Guarda el resumen final en un archivo del proyecto si la persona lo pide.

## Cuándo no usarla
Para generar un diseño desde cero (de-idea-a-diseno) o cuando la persona solo quiere ejecutar un plan ya cerrado.

## Formato de salida
Rondas de preguntas numeradas con recomendación; al final, lista de decisiones acordadas.

## Verificación
Ninguna pregunta depende de otra abierta en la misma ronda y ningún dato que se podía buscar se le preguntó a la persona.
