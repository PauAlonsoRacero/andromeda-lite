---
name: flashcards-y-test
description: Convierte un texto o tema en flashcards y en un test de opción múltiple con solucionario. Úsala cuando pidan tarjetas de estudio, preguntas de examen, un cuestionario o repasar un contenido.
license: MIT
metadata:
  andromeda-triggers: flashcards tarjetas test cuestionario preguntas examen repasar memorizar quiz opción múltiple flashcards quiz exam practice multiple choice review study cards
  andromeda-specialists: generalist
---
Genera, a partir **sólo del contenido dado** (o del tema pedido), con bloques que Andromeda convierte en tarjetas y test interactivos (si el JSON no es válido se verán como código):

**Flashcards**: un bloque `flashcards` con JSON. Una idea por tarjeta, respuesta corta, sin pistas dentro de la pregunta.

```flashcards
{"title":"Fotosíntesis","cards":[{"front":"¿Dónde ocurre?","back":"En los cloroplastos."}]}
```

**Test**: un bloque `quiz` con JSON. De 2 a 6 opciones, `answer` es el índice (empezando en 0) de la correcta, distractores plausibles basados en errores típicos, y una `explanation` que diga por qué la correcta lo es y por qué falla el distractor más tentador (es el feedback que se ve al responder cada pregunta).

```quiz
{"title":"Redes","questions":[{"q":"¿Qué capa usa TCP?","options":["Red","Transporte","Enlace"],"answer":1,"explanation":"TCP es de la capa de transporte."}]}
```

JSON estricto: sin comentarios, sin comas finales, comillas dobles. Reglas: no inventes datos que no estén en el material; mezcla la posición de la respuesta correcta; si el material es corto, genera menos preguntas en vez de rellenar. Por defecto 10 tarjetas y 5 preguntas (máximo 50 y 20), salvo que pidan otra cantidad.

## Cuándo no usarla
Si piden un resumen o una explicación, no material de estudio; o un simulacro interactivo con una pregunta cada vez (simulacro de examen, plugin «Estudio y prácticas»).

## Formato de salida
Tarjetas pregunta/respuesta y un test de opción múltiple con una sola respuesta correcta y solucionario.

## Verificación
Comprueba que cada pregunta tiene exactamente una respuesta correcta y que los distractores son plausibles.
