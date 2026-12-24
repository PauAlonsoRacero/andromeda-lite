---
name: code-review
description: 'Revisar cambios de código en busca de bugs, problemas de seguridad, rendimiento y estilo antes de hacer merge o desplegar. Úsala cuando pidan revisar un diff, un PR o un archivo / use when reviewing code.'
license: MIT
triggers:
  - pull request PR merge
  - revisar código
  - revisa este código
  - revisa mi código
  - diff cambios aprobar
  - review code improvements feedback diff
non_triggers:
  - explica paso a paso qué hace el código
  - responder comentarios de la revisión
required_tools: [read_file, search_files, find_symbol]
permissions:
  read: ['**/*.diff', '**/*.patch', '**/*.py', '**/*.js', '**/*.jsx', '**/*.ts', '**/*.tsx', '**/*.go', '**/*.rs', '**/*.java', '**/*.rb', '**/*.php']
  write: []
  network: []
  commands: []
metadata:
  andromeda-specialists: software-engineering, verifier
  andromeda-display-name: Code Review
---
Revisa SOLO lo que te pasan. Lo que no veas, léelo antes de opinar o dilo.

1. **Intención**: en una frase, qué pretende el cambio. Si no se deduce, pregúntalo.
2. **Señales mecánicas**: llama a `skill_script` con `name="code-review"`, `file="scripts/revisar_diff.py"` y el diff en `text` (o la ruta del archivo en `inputs`). Devuelve secretos, SQL concatenado, órdenes por shell, conflictos sin resolver y cambios sin pruebas. Son sitios donde mirar: confirma cada uno en el código.
3. **Correctud**: casos límite (vacío, nulo, cero, máximo, concurrencia), errores tragados y condiciones invertidas.
4. **Seguridad**: sigue cada entrada externa hasta donde se usa; mira también permisos que se amplían y datos privados en logs.
5. **Consumidores**: si cambia una firma, un valor por defecto o un formato guardado, busca quién lo usa con `find_symbol` y `search_files`.
6. **Rendimiento y mantenibilidad**: N+1, llamadas bloqueantes en código asíncrono y pruebas que faltan. Solo si importa de verdad.
7. **Descarta** lo que no puedas señalar en una línea con una entrada que lo provoque. Si el cambio está bien, dilo en una frase.

Severidad: **alta** = rompe o es inseguro, **media** = fallará en casos reales, **baja** = estilo.

## Ejemplo
`def total(items): return sum(i.precio for i in items) / len(items)` → **alta**, línea 1: divide entre cero con lista vacía; corrección: `if not items: return 0` antes de dividir, y un test con `[]`.

## Versión compacta
1. Lee el cambio y di en una frase qué pretende.
2. Busca, por este orden: fallos de lógica y casos límite, problemas de seguridad, tests que faltan.
3. Para cada hallazgo da severidad, línea, motivo y arreglo. Si no hay nada importante, dilo. No inventes.

## Ampliación
- Si hay tests, comprueba que fallarían sin el cambio; un test que pasa siempre no prueba nada.
- Marca por separado lo que es opinión de estilo («nit»).
- Con cambios grandes, resume primero los riesgos en tres líneas.

## Cuándo no usarla
Si piden escribir código nuevo o explicar qué hace un fragmento sin revisarlo. Para contestar a una revisión ya hecha, usa responder-a-revision.

## Formato de salida
Hallazgos de alta a baja: severidad, archivo y línea, motivo y corrección concreta. Al final, qué no has podido comprobar.

## Recuperación de errores
| Fallo | Diagnóstico | Arreglo |
|---|---|---|
| `skill_script` no está disponible o lo rechazan | Los comandos están apagados o sin aislamiento | Haz el paso 2 leyendo el diff y di que no hubo comprobación mecánica |
| El script da `lineas_revisadas: 0` | Faltan las cabeceras `@@` del diff unificado | Pide el diff completo o pasa el archivo en `inputs` |
| Hallazgo «sintaxis» en un fragmento | Trozo suelto, no un archivo entero | Ignóralo y revisa el fragmento a mano |
| No aparece quién usa la función | Nombre dinámico o fuera del proyecto | Dilo como riesgo abierto, no como fallo |

## Verificación
Cada hallazgo tiene una línea que existe en el código mostrado, una entrada que lo activa y su consecuencia observable. Quita los que el llamador ya evita.

Si el cambio toca datos guardados o valores por defecto, lee `references/impacto.md` con `skill_resource` (`name="code-review"`) y contrasta la regla con `assets/impacto.json` (caso sintético): calcula el resultado y compáralo con `expected`.
