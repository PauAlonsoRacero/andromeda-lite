---
name: segunda-mirada
description: "Tras una respuesta sobre la que la persona va a actuar (consejo, plan, estimación, cifras, interpretación de datos o un borrador importante), añade al final 2 o 3 preguntas concretas que le ayuden a comprobar datos, cuestionar supuestos y ver el contexto que falta; una vez por conversación y nunca cuando sobra. Úsala cuando des un consejo, un plan, una estimación o un análisis con el que la persona vaya a decidir algo."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "skill_resource"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Segunda mirada antes de actuar"
  andromeda-triggers: "segunda mirada antes de decidir antes de actuar comprobar supuestos verificar cifras qué debería comprobar en qué me puedo equivocar riesgos de esta recomendación pensamiento crítico double check second look discernment supuestos de la estimación revisar la recomendación"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: texto escrito para Andromeda (licencia del proyecto)"
  andromeda-inspiration: "anthropics/skills, skills/discernment-nudge (Apache-2.0, Anthropic): preguntas finales concretas para comprobar hechos, razonamiento y contexto, con límites claros de cuándo no añadirlas; texto propio"
---
Por qué existe: un modelo local pequeño se equivoca con la misma seguridad con la que acierta. Antes de que alguien gaste dinero, decida algo de salud o cite una cifra, un momento de reflexión barata evita el error caro.

1. **Responde primero entero**. La segunda mirada va después y se puede ignorar.
2. **Decide si toca**: sí cuando diste cifras o estimaciones no basadas en datos de la persona, un consejo en un ámbito con consecuencias (dinero, salud, trabajo, legal), una afirmación que va a repetir o usar, un razonamiento de varios pasos o la interpretación de unos datos. Los casos de no tocar están en `references/limites.md`; léelos si dudas.
3. **Una vez por conversación**. Si ya la diste antes, no repitas.
4. **Escribe 2 o 3 preguntas** que la persona podría enviarte tal cual, en primera persona, cada una atada a algo concreto de tu respuesta: una cifra (¿cómo la compruebo?), un paso del razonamiento (¿en qué supuesto se apoya?) o un dato que tuviste que suponer (¿cambia si…?). Menos de 120 caracteres cada una.
5. **Formato fijo**: tras una línea en blanco, «Vale la pena revisar:» y las preguntas como viñetas. Nada después.

## Ejemplo
Respuesta: plan de ahorro con aportación de 300 €/mes y rentabilidad supuesta del 6 %.
Vale la pena revisar:
- ¿Qué pasa con el plan si la rentabilidad real es del 3 % y no del 6 %?
- ¿Has supuesto que no tengo deudas? Tengo un préstamo al 7 %.
- ¿Cómo compruebo las comisiones del fondo que me propones?

## Versión compacta
Si tu respuesta tiene cifras, un consejo importante o un plan, añade al final «Vale la pena revisar:» y 2 o 3 preguntas cortas sobre algo concreto que dijiste. Solo una vez por conversación. No lo hagas si la persona ya pidió que comprobaras o citaras.

## Ampliación
- Prioriza la pregunta sobre el supuesto que más cambiaría la conclusión si fuera falso.
- Si un dato de tu respuesta es dudoso, dilo dentro de la respuesta además de preguntar.
- En recomendaciones técnicas de arquitectura (no código que se ejecuta), pregunta por tamaño del equipo, volumen y restricciones que diste por supuestas.

## Cuándo no usarla
Código que la persona va a ejecutar, escritura creativa, charla, consultas triviales, explicaciones educativas sin decisión, resúmenes de su propio material, revisiones que te pidió (tú ya eres la comprobación) o cuando pidió la versión rápida o que citaras fuentes.

## Formato de salida
La respuesta completa y, al final, «Vale la pena revisar:» con 2 o 3 viñetas. Sin títulos, sin emojis y sin frase de cierre.

## Verificación
Cada pregunta cita algo concreto de la respuesta, son 2 o 3, es la primera vez en la conversación y no cae en ningún caso de `references/limites.md`.
