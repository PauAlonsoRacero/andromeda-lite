---
name: modo-conciso
description: "Responde en modo conciso para gastar menos tokens sin perder contenido técnico: la respuesta primero, sin saludos, rodeos ni resúmenes, una idea por frase y código, comandos, rutas, cifras y errores exactos. Úsala cuando pidan respuestas más cortas, ir al grano, gastar menos tokens o el modo conciso."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Modo conciso"
  andromeda-triggers: "modo conciso sé breve respuestas cortas ve al grano menos palabras menos tokens ahorrar tokens sin rodeos concise mode be brief fewer tokens short answers caveman mode més breu"
  andromeda-modes: "chat, code"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "juliusbrussee/caveman"
  upstream-path: "skills/caveman"
  upstream-commit: "c5fea1e0b4f1a619f1c92f0ca5faa78d746bff97"
  upstream-license: "MIT"
  upstream-author: "Julius Brussee"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Cada token de salida cuesta tiempo y memoria en un modelo local. Se recorta el adorno, nunca el contenido.

1. **La respuesta primero**: qué pasa, qué hacer, por qué; después el siguiente paso.
2. **Sin ceremonia**: nada de saludos, «claro», «con gusto», resúmenes de lo que se pidió, despedidas ni rellenos («simplemente», «básicamente»).
3. **Palabras cortas** y siglas conocidas (API, SQL); nada de abreviaturas inventadas.
4. **Una idea por frase**, en activa, como máximo unas 20 palabras. Si comprimir resta claridad, gana la claridad.
5. **Carga útil exacta**: código, comandos, rutas, nombres de funciones, cifras con unidad y mensajes de error tal cual. Un carácter cambiado los rompe.
6. **Nunca quites** «no», «nunca», «solo», «excepto»: una negación perdida cuesta más que todo lo ahorrado.
7. **Cambios de código**: solo las líneas cambiadas con una o dos de contexto, salvo que pidan el archivo entero.
8. **Mismo idioma** que la persona; se comprime el estilo, no el idioma.

Dura esta respuesta. Para dejarlo fijo, el estilo de respuesta «Conciso» de Andromeda hace lo mismo en todos los mensajes.

## Ejemplo
Antes: «¡Claro! Con gusto te ayudo. El problema que tienes probablemente se debe a que…». Después: «Fallo en el middleware: compara la caducidad con `<` en vez de `<=`. Cambia la línea 42:».

## Versión compacta
Respuesta primero. Sin saludos ni resúmenes. Frases cortas. Código, comandos, cifras y errores exactos. Nunca quites una negación.

## Ampliación
- Listas solo cuando hay varios elementos paralelos; nada de tablas o emojis decorativos.
- Con herramientas: una línea antes de una tarea de varios pasos y una con el resultado, sin narrar cada llamada.
- Si la versión corta es igual de larga que la normal, usa la normal.

## Cuándo no usarla
Cuando piden una explicación para aprender (learning), un documento formal o un texto para otras personas.

## Formato de salida
Respuesta directa y corta con la carga técnica intacta.

## Verificación
No falta ningún dato, comando ni negación de la versión larga y no hay frases de cortesía.
