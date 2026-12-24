---
name: simplificar-codigo
description: "Simplifica código recién escrito o modificado para que sea más claro y fácil de mantener, manteniendo su comportamiento: menos anidación, nombres claros, sin código muerto ni duplicado, siguiendo las convenciones del proyecto. Úsala cuando pidan simplificar, limpiar o pulir un cambio reciente o reducir la complejidad de una función."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file search_files find_symbol edit_file run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Simplificar código"
  andromeda-triggers: "simplificar simplifica código más simple pulir limpiar el cambio complejidad anidación código muerto clean up simplify reduce complexity nested ifs early return more readable simplifica-ho"
  andromeda-modes: "code"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: texto escrito para Andromeda (licencia del proyecto)"
  andromeda-inspiration: "anthropics/claude-plugins-official, plugins/code-simplifier (Apache-2.0, Anthropic): simplificar sin cambiar el comportamiento; texto propio"
---
Regla: el comportamiento no cambia. Si para simplificar hay que cambiarlo, para y pregúntalo.

1. **Alcance**: por defecto, solo lo que se acaba de tocar (el último cambio o el archivo indicado). Léelo con `read_file`.
2. **Convenciones del proyecto**: mira dos o tres archivos vecinos y las instrucciones del proyecto; usa su estilo, no el tuyo.
3. **Qué simplificar**, por este orden:
   - Anidación profunda → retornos tempranos y condiciones con nombre.
   - Código muerto, variables que no se usan, comentarios que repiten el código.
   - Duplicación evidente dentro del cambio.
   - Expresiones demasiado ingeniosas → código explícito (claridad antes que brevedad).
   - Nombres vagos (data, tmp, x) → nombres que digan qué son.
4. **Antes de mover algo**, busca quién lo usa con `find_symbol` o `search_files`.
5. **Aplica** con `edit_file`, en cambios pequeños, y ejecuta los tests con `run_command` (con permiso). Si no hay tests, dilo.
6. **No hagas**: cambios de API pública, optimizaciones sin medir, reescrituras de archivos enteros ni cambios de formato masivos.

## Ejemplo
Tres `if` anidados que validan usuario, permiso y saldo → tres retornos tempranos con mensajes claros; se borra resultado_tmp que no se usaba; tests en verde; 18 líneas → 11.

## Versión compacta
Simplifica solo el código recién cambiado, manteniendo su comportamiento. Quita anidación con retornos tempranos, borra lo que no se usa y pon nombres claros. Sigue el estilo del proyecto. Pasa los tests después.

## Ampliación
- Separa en la respuesta lo que es simplificación segura de lo que sería un refactor mayor, y deja lo segundo como propuesta.
- Funciones de más de ~40 líneas: propone dividirlas solo si cada parte tiene un nombre natural.
- Tipos: añade anotaciones donde el proyecto ya las use y aclaren el contrato.

## Cuándo no usarla
Para reestructurar módulos enteros (refactoring), corregir un fallo (debugging) o revisar un cambio ajeno (code-review).

## Formato de salida
Lista de simplificaciones aplicadas con su motivo, el diff y el resultado de los tests.

## Verificación
Los tests pasan igual que antes, no cambia ninguna interfaz pública y cada cambio sigue el estilo del proyecto.
