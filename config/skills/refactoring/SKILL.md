---
name: refactoring
description: 'Reestructurar o limpiar código existente sin cambiar su comportamiento, reducir duplicación y mejorar la legibilidad. Úsala cuando pidan limpiar o reestructurar código sin cambiar su comportamiento / use when refactoring.'
license: MIT
metadata:
  andromeda-triggers: refactor refactorizar limpiar duplicación legacy reestructurar deuda técnica refactor clean up duplicated duplication restructure legacy technical debt
  andromeda-specialists: software-engineering
  andromeda-display-name: Refactoring
---
Al refactorizar:

1. **Regla de oro**: el comportamiento observable no cambia. Si cambia, no es un refactor, es una reescritura, y debe decirse.
2. **Red de seguridad primero**: localiza los tests que cubren el código (`search_files` con el nombre de la función). Sin tests, el primer paso es escribirlos.
3. **Encuentra a todos los llamadores** (`find_symbol`, `search_files`) antes de cambiar una firma o mover algo.
4. **Un cambio a la vez**, verificable: renombrar, extraer función, mover, simplificar condición. No mezcles pasos ni cambies lógica de paso.
5. **Extrae** cuando puedas darle un nombre claro; si no sabes cómo llamarla, quizá no es una unidad real.
6. **Duplicación**: tres repeticiones son señal para abstraer; dos, muchas veces no. La abstracción prematura cuesta más que la duplicación.
7. Tras cada paso, ejecuta los tests (`run_command`, con permiso) o di que no se pudieron ejecutar.

Muestra el antes y el después, y di explícitamente qué garantiza que el comportamiento no cambió.

## Ejemplo
Tres funciones repiten «quitar espacios, minúsculas, validar @» para emails → extraer `normalizar_email(texto)`, sustituir las tres llamadas, tests existentes en verde. No se cambia el mensaje de error: eso sería otro cambio.

## Versión compacta
No cambies lo que hace el código, solo cómo está escrito. Antes, mira qué tests lo cubren y quién lo llama. Haz un cambio pequeño cada vez y comprueba con los tests. Enseña antes y después.

## Ampliación
- Código heredado sin tests: escribe primero «tests de caracterización» que fijen lo que hace hoy, aunque sea raro.
- Cambios grandes: migra por partes (nueva función al lado, mueve llamadores, borra la vieja) en vez de un salto.
- Si el refactor toca una API pública, separa: primero el refactor interno, después el cambio de interfaz con aviso.

## Cuándo no usarla
Si piden cambiar el comportamiento o añadir funciones, o no hay pruebas ni forma de comprobar que nada se rompe. Para reducir complejidad de un cambio recién hecho, usa simplificar-codigo.

## Formato de salida
Cambios pequeños y ordenados, cada uno con su motivo, sin alterar el comportamiento.

## Verificación
Antes de extraer una función, congela las salidas y los efectos observables. Compara la versión actual y la candidata con las mismas entradas y un reloj fijo.

Si el caso exige profundizar en «Extracción de una transición de estados», tras activar la skill con `use_skill`, llama a `skill_resource` con `name="refactoring"` y `file="references/contrato.md"`. Para contrastar la regla, carga `assets/contrato.json` con la misma herramienta, calcula el resultado y compáralo con `expected`. Es un caso sintético. Repite la comprobación con el material real y señala cualquier limitación.

Comprueba que las pruebas existentes siguen pasando; si no las hay, propón primero las pruebas mínimas.
