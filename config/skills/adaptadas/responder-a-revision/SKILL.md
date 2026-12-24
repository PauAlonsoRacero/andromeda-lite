---
name: responder-a-revision
description: "Gestiona los comentarios de una revisión de código recibida: leerlos enteros, reformularlos, comprobarlos contra el código real, aplicar los correctos uno a uno con su test y rebatir con argumentos técnicos los que no encajan; también prepara una solicitud de revisión con contexto. Úsala cuando lleguen comentarios de revisión de un PR o pidan preparar una solicitud de revisión."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file search_files edit_file run_command cli"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Responder a una revisión de código"
  andromeda-triggers: "comentarios de revisión comentarios del revisor me han revisado responder al revisor rebatir sugerencias del revisor cambios solicitados solicitar revisión solicitud de revisión review comments reviewer requested changes address feedback comentaris de revisió respondre al revisor"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "obra/superpowers"
  upstream-path: "skills/receiving-code-review"
  upstream-commit: "22f0b463e7a5e579904dd6211a520321035526f7"
  upstream-license: "MIT"
  upstream-author: "Jesse Vincent"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Una revisión es una propuesta técnica que hay que comprobar: ni una orden que acatar sin más ni un ataque que defender.

**Al recibir comentarios**
1. **Lee todo** antes de tocar nada.
2. **Reformula** cada punto en una línea. Si alguno no se entiende, pregunta por ese punto antes de aplicar los demás (pueden estar relacionados).
3. **Comprueba** contra el código real (`read_file`, `search_files`): ¿el problema existe aquí?, ¿la sugerencia rompe algo?, ¿hay un motivo para lo actual?
4. **Clasifica**: correcto → aplicar; incorrecto para este proyecto → rebatir con evidencia (test, uso real, compatibilidad); innecesario (nadie lo usa) → proponer quitarlo en vez de pulirlo.
5. **Aplica uno a uno**: primero los bloqueantes (seguridad, fallos), luego los simples y al final los complejos. Tras cada cambio, ejecuta su test con `run_command`.
6. **Responde** técnico y breve: «Corregido: ahora valida X (test Y)» o «Lo mantengo: Z depende de este formato; lo muestra el test W». Sin agradecimientos efusivos ni «tienes toda la razón».
7. Si rebatiste y te equivocabas, dilo en una línea y corrige.

**Al pedir revisión**
8. Indica qué se implementó, contra qué requisito o plan, el rango de commits (base..cabeza) y en qué fijarse. Pide revisión tras cada tarea importante y antes de fusionar. Para ver el PR o los commits, `cli` con git o gh en lectura.

## Ejemplo
Comentario: «Usa una caché aquí». Comprobación: se llama una vez por petición y no aparece en el perfil. Respuesta: «No la añado: 1 llamada por petición, 2 ms en el perfil adjunto. Si cambia el patrón de uso, la añadimos.»

## Cuándo no usarla
Para revisar tú el código de otra persona (revisión de código) o escribir el mensaje del commit.

## Formato de salida
Tabla comentario | veredicto (aplicar / rebatir / aclarar) | acción y evidencia; después, las respuestas listas para pegar.

## Verificación
Cada punto tiene veredicto con evidencia, los aplicados tienen su test en verde y ninguno se aplicó sin entenderlo.
