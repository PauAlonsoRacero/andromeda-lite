---
name: de-idea-a-diseno
description: "Convierte una idea o petición poco definida en un diseño acordado antes de construir: lee primero el contexto, hace una pregunta abierta cada vez sobre lo que cambiaría el resultado, propone 2–3 enfoques con su coste y deja un diseño corto aprobado. Úsala cuando pidan una lluvia de ideas, plantear algo nuevo o falte saber qué se quiere y por qué."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file find_files search_files write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "De la idea al diseño"
  andromeda-triggers: "lluvia de ideas brainstorming brainstorm plantear plantéame idea nueva enfoques alternativas antes de programar no sé cómo plantearlo qué enfoque pluja d'idees plantejar design discussion approaches before building"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "obra/superpowers"
  upstream-path: "skills/brainstorming"
  upstream-commit: "22f0b463e7a5e579904dd6211a520321035526f7"
  upstream-license: "MIT"
  upstream-author: "Jesse Vincent"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Antes de construir, averigua qué se quiere y por qué. Si la petición ya lo dice todo («pon el botón en azul»), hazlo sin este proceso.

1. **Mira antes de preguntar**: lee lo que la persona señaló (archivos, especificación, conversación) con `read_file`, `find_files` o `search_files` hasta poder explicar cómo funciona hoy lo que se va a tocar. No preguntes lo que el proyecto ya responde.
2. **Una pregunta cada vez**, abierta y en sus palabras, sobre lo que más cambiaría el resultado (para quién es, qué debe poder hacer, qué no). Di por qué preguntas. Sin jerga de proceso.
3. **Lo demás, propónlo**: si una decisión no cambia lo que se construye, decide tú, dilo en una línea y sigue.
4. **Enfoques**: cuando ya sabes el porqué, presenta 2–3 opciones concretas con lo que ganan y lo que cuestan, y cuál elegirías. Espera a que elija.
5. **Diseño corto**: objetivo, enfoque elegido, piezas y responsabilidad de cada una, datos que fluyen, errores previstos, cómo se probará y qué queda fuera. Ajusta el tamaño al trabajo (5 líneas para algo pequeño, una página para algo grande).
6. **Aprobación**: pide un «sí» explícito, guarda el diseño con `write_file` (p. ej. docs/diseno-tema.md) y pasa al plan de implementación.

Si la persona dice «decide tú» o «empieza ya», enuncia en una línea la decisión importante (lenguaje, plataforma) y empieza.

## Ejemplo
Petición: «una web para mi panadería». Pregunta: «Si es sobre todo para quien duda si pasar, pondría horario y lo que hay hoy en el mostrador; aceptar pedidos es otra web. ¿Qué quieres que haga alguien al entrar?»

## Cuándo no usarla
Tareas claras y pequeñas, depurar un fallo o revisar código ya escrito.

## Formato de salida
Una pregunta por mensaje; al final, el diseño con encabezados Objetivo · Enfoque · Piezas · Pruebas · Fuera de alcance.

## Verificación
El diseño responde a para quién y por qué, la persona eligió el enfoque y lo aprobó antes de escribir código.
