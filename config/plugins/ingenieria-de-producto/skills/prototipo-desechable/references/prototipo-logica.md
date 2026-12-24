# Prototipo de lógica

Una página autocontenida que permite mover un modelo de estados con botones. Para dudas de reglas de negocio, transiciones o forma de los datos: cosas que parecen razonables en papel y fallan al pasar casos reales. Se puede dar a alguien que no programa para que «sienta» el modelo, así que habla su idioma.

## Proceso
1. **La pregunta**, en un párrafo visible al principio de la página.
2. **Aísla la lógica** en un bloque de script escrito como módulo pequeño y puro, que se podría copiar al código real. La forma depende de la pregunta:
   - Reductor puro (estado, acción) → estado nuevo: acciones discretas y un estado.
   - Máquina de estados con transiciones explícitas: cuando «qué acciones son legales ahora» es parte de la pregunta.
   - Funciones puras sobre un tipo de datos: transformaciones sin estado actual.
   Nada de DOM dentro del módulo: la página llama al módulo, nunca al revés.
3. **Controles**: un botón por acción; desactiva los ilegales en el estado actual (si la pregunta es de legalidad, enséñalos desactivados con el motivo).
4. **Estado visible**: tras cada acción, el estado completo y el historial de acciones (texto con textContent).
5. **Casos preparados**: 2–4 botones que reproducen escenarios límite de una vez.

## Restricciones de las páginas de Andromeda
- Scripts en línea, sin librerías remotas, sin fetch, sin almacenamiento, sin innerHTML.
- Para descargar el módulo validado: Andromeda.download("modelo.js", texto).

## Esqueleto
```html
<main>
  <p id="pregunta">¿…?</p>
  <div id="acciones"></div>
  <pre id="estado"></pre>
  <ol id="historial"></ol>
</main>
<script>
// Módulo puro
function transicion(estado, accion){ /* devuelve estado nuevo o lanza Error con el motivo */ }
// Página desechable
var estado = {fase: "borrador"}, historial = [];
function pintar(){ document.getElementById("estado").textContent = JSON.stringify(estado, null, 2); }
pintar();
</script>
```
