---
name: debugging
description: 'Diagnosticar por qué un programa falla, lanza una excepción, da un resultado incorrecto o se comporta de forma inesperada. Úsala cuando algo falle o dé un error / use when debugging.'
license: MIT
triggers:
  - error excepción bug falla
  - traceback stacktrace
  - TypeError NullPointer crash
  - falla exception crash crashes failing
  - stack trace not working broken wrong result
non_triggers:
  - añade manejo de errores
  - qué significa la palabra bug
required_tools: [read_file, search_files, run_command]
permissions:
  read: ['**/*.log', '**/*.txt', '**/*.out', '**/*.err']
  write: []
  network: []
  commands: []
metadata:
  andromeda-specialists: software-engineering
  andromeda-display-name: Debugging
  andromeda-inspiration: "proceso de 4 fases de obra/superpowers (skills/systematic-debugging, MIT, Jesse Vincent); texto propio"
---
Regla: **sin causa raíz no hay arreglo**. No toques código hasta el paso 5.

1. **Lee el error entero**. Con una traza o un log, llama a `skill_script` con `name="debugging"`, `file="scripts/analizar_traza.py"` y la traza en `text` (o la ruta del log en `inputs`). Devuelve la causa primero, el último marco de tu código («mira_aqui») y cuántas veces se repite. Abre ese archivo con `read_file`.
2. **Reproduce** con la entrada mínima (`run_command`, con permiso). Si no se puede, reúne datos (versiones, entrada real, logs) en vez de adivinar.
3. **Mira qué cambió** y compara con un caso parecido que sí funciona. Si hay varias piezas (cliente → API → base de datos), comprueba qué entra y qué sale en cada frontera.
4. **Una hipótesis cada vez**, comprobable: «X es None aquí porque Y» sirve; «será la caché» no. Pruébala con el cambio más pequeño.
5. **Arregla la causa, no el síntoma**: un test que reproduzca el fallo (rojo), un único cambio y el test en verde. Un try/except que silencia el error no arregla nada.
6. **Si tres arreglos seguidos fallan**, para: probablemente falla el diseño. Explícalo antes de seguir.

## Ejemplo
`KeyError: 'email'` en el registro. Evidencia: solo falla con usuarios importados del CSV, que no traen esa columna. Hipótesis: el importador no rellena «email». Test que falla con un usuario sin email → el importador pone None y el registro lo valida → test en verde.

## Versión compacta
1. Lee el error entero y reproduce el fallo con el caso más pequeño.
2. Mira qué cambió y prueba una sola hipótesis cada vez.
3. Arregla la causa, no el síntoma, y comprueba con un test que antes fallaba.

## Ampliación
- Busca dónde nace el valor malo, no dónde explota: sigue la variable hacia atrás con `search_files`.
- Bisección: si funcionaba en una versión anterior, parte el historial por la mitad hasta el cambio culpable.
- Tras el arreglo, busca el mismo patrón en otros sitios.

## Cuándo no usarla
Si el programa funciona y lo que se pide es una mejora o una función nueva.

## Formato de salida
Causa raíz, evidencia, arreglo concreto y cómo comprobar que quedó resuelto. Si la causa no está demostrada, llámala hipótesis.

## Recuperación de errores
| Fallo | Diagnóstico | Arreglo |
|---|---|---|
| El script responde `encontrada: false` | Sin traza o de otro lenguaje | Busca la primera línea con error y sus 20 anteriores |
| «mira_aqui» vacío | Todos los marcos son de librerías | Mira qué valor le pasó tu código a la primera llamada |
| No se reproduce | Falta el dato, la versión o el orden real | Pide la entrada exacta y registra valores en la frontera sospechosa |
| `run_command` denegado | Sin permiso para ejecutar | Da la orden exacta para que la lance la persona y espera su salida |

## Verificación
La prueba fallaba antes del arreglo y pasa después, y el arreglo explica todos los síntomas. Si algo no se ejecutó, dilo.

Si el fallo va y viene o depende del orden, lee `references/carrera.md` con `skill_resource` (`name="debugging"`) y contrasta la regla con `assets/carrera.json` (caso sintético): calcula el resultado y compáralo con `expected`.
