---
name: coescribir-documento
description: "Escribe junto a la persona un documento importante (propuesta, especificación, documento de decisión, informe) en tres fases: reunir el contexto con preguntas, construir sección a sección con su visto bueno y probarlo como lo leería alguien sin contexto. Úsala cuando pidan redactar juntos una propuesta, un RFC, una especificación o un documento de decisión."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_document search_docs read_file write_file edit_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Coescribir un documento"
  andromeda-triggers: "coescribir redactar juntos escribir conmigo propuesta especificación spec RFC documento de decisión borrador iterar secciones revisar con lectores PRD co-author draft proposal decision doc escribir contigo contigo especificación técnica coescribamos redactemos"
  andromeda-modes: "chat, code"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: texto escrito para Andromeda (licencia del proyecto)"
  andromeda-inspiration: "anthropics/skills, skills/doc-coauthoring (Apache-2.0, Anthropic): flujo en tres fases con prueba de lector; texto propio"
---
Objetivo: un documento que funcione para quien lo lea sin haber estado en la conversación.

1. **Ofrece el método** en una frase (contexto, secciones, prueba de lector). Si prefiere ir por libre, ve por libre.
2. **Contexto**: quién lo va a leer, qué decisión o acción busca, plazo, y qué material hay. Lee lo que te pasen con `read_document` o `read_file`; busca en sus documentos con `search_docs`. Haz las preguntas de una en una o en una lista corta, no un interrogatorio.
3. **Estructura**: propone el índice (3–7 secciones) según el tipo: propuesta (problema, propuesta, coste, riesgos, decisión pedida), especificación (objetivo, alcance, requisitos, fuera de alcance, preguntas abiertas), decisión (contexto, opciones, recomendación, consecuencias).
4. **Sección a sección**: para cada una, primero lluvia de ideas con lo que podría ir; la persona elige; redactas; pides ajustes concretos. No escribas todo de golpe.
5. **Prueba de lector**: relee el documento como alguien sin contexto y anota preguntas que se haría, términos sin definir y saltos lógicos. Corrige o pregunta.
6. **Guarda** con `write_file` o `edit_file` solo con su permiso; marca los supuestos con [por confirmar].

## Ejemplo
Propuesta «migrar el correo a otro proveedor» para dirección: índice de 5 secciones; en «Coste» falta el precio por usuario → [por confirmar]; la prueba de lector detecta que «MX» no está definido → se añade una línea.

## Versión compacta
Pregunta para quién es y qué debe conseguir. Propón un índice corto. Escribe una sección cada vez y pide visto bueno. Al final, léelo como alguien sin contexto y arregla lo que no se entienda. Marca lo que falte con [por confirmar].

## Ampliación
- Resumen ejecutivo de 3 líneas al principio, escrito al final.
- Lleva una lista de «preguntas abiertas» viva y ciérrala antes de entregar.
- Para documentos que leerá otra IA, elimina referencias implícitas a la conversación («como dijimos»).
- Ofrece una versión corta (una página) si el lector principal tiene poco tiempo.

## Cuándo no usarla
Para un correo o un mensaje corto (redaccion-de-correo), documentación técnica de un producto (technical-writing) o un texto que la persona quiere sin intervenir.

## Formato de salida
Índice acordado, documento por secciones y lista de supuestos y preguntas abiertas.

## Verificación
Cada sección tiene el visto bueno de la persona, no hay datos inventados y la prueba de lector no deja preguntas sin respuesta.
