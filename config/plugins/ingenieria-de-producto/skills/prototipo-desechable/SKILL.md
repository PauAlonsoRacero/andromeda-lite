---
name: prototipo-desechable
description: "Construye un prototipo desechable que responda a una pregunta de diseño: si la duda trata de lógica o de estados, una página interactiva de Andromeda con controles que mueven un modelo puro; si trata del aspecto, varias variantes radicalmente distintas que se comparan en la misma vista. Úsala cuando pidan un prototipo rápido, probar si un modelo de estados tiene sentido o ver varias opciones de una vista antes de decidir."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "artifact_templates artifact_create artifact_patch artifact_check read_file find_files write_file skill_resource"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Prototipo desechable"
  andromeda-triggers: "prototipo prototipo rápido prototipo desechable maqueta interactiva probar el modelo de estados máquina de estados variantes de una vista varias opciones de diseño throwaway prototype prototype this sanity check the logic ui variants prototip ràpid"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "mattpocock/skills"
  upstream-path: "skills/engineering/prototype"
  upstream-commit: "4cf254eb8ad1036500595515332f8b3030c25cce"
  upstream-license: "MIT"
  upstream-author: "Matt Pocock"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Un prototipo: **código para tirar que responde a una pregunta**. La pregunta decide su forma.

1. **Elige la rama**: «¿esta lógica o este modelo de estados tiene sentido?» → lógica (`references/prototipo-logica.md`). «¿Cómo debería verse?» → interfaz (`references/prototipo-interfaz.md`). Si resulta ambiguo y la persona no está, decide por el código cercano (un módulo → lógica; una página → interfaz) y escribe el supuesto arriba del prototipo.
2. **Escribe la pregunta** en el propio prototipo, visible, en un párrafo. Un prototipo que responde a otra pregunta, tiempo perdido.
3. **Desechable y marcado**: nombre que diga «prototipo» y nada que parezca código de producción. En Andromeda lo natural: una página interactiva (`artifact_create`, mira antes `artifact_templates`); si vive en el proyecto, junto al módulo al que sirve y fuera del camino principal.
4. **Arranque trivial**: la página se abre sin instalar nada; un prototipo en el proyecto se lanza con un único comando.
5. **Sin persistencia**: el estado vive en memoria. Si la pregunta trata justo de la persistencia, usa un archivo local con nombre «PROTOTIPO-borrar».
6. **Sin pulido**: ni tests, ni manejo de errores más allá de que funcione, ni abstracciones.
7. **Enseña el estado**: tras cada acción (lógica) o cambio de variante (interfaz), muestra el estado completo.
8. **Cierra**: lleva la decisión validada al código real y deja escrito el veredicto y la pregunta que resolvió (en el ticket o en las notas). El prototipo se conserva aparte, no en el código principal.

## Ejemplo
Pregunta: «¿un pedido puede pasar de "enviado" a "cancelado"?». Página con el reductor puro de estados de pedido, botones por acción (pagar, enviar, cancelar, devolver) y el estado y el historial visibles tras cada clic. Al probar «enviar → cancelar» el modelo lo permite sin reembolso → se decide añadir el estado «devolución solicitada».

## Versión compacta
Escribe la pregunta arriba. Si trata de lógica: página con controles que llaman a una función pura y muestran el estado. Si trata del aspecto: 3 variantes muy distintas con un selector. Sin guardar nada y sin pulir. Al acabar, apunta la respuesta.

## Ampliación
- El módulo de lógica se escribe puro (sin DOM) para poder llevarlo al código real si se valida.
- Variantes de interfaz con datos reales del proyecto (copia de ejemplo), no con texto de relleno: en el vacío todo parece bien.
- Limita a 3–5 variantes y que difieran en estructura, no en colores.

## Cuándo no usarla
Para construir la funcionalidad definitiva (desarrollo-de-funcionalidad), dar estilo a una página final (direccion-visual) o probar una web que ya existe (probar-app-web).

## Formato de salida
Pregunta, rama elegida, el prototipo y, al cerrar, el veredicto con lo que se lleva al código.

## Verificación
La pregunta está escrita en el prototipo, se abre sin pasos extra, muestra el estado tras cada acción y `artifact_check` pasa.
