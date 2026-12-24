# Gráficos interactivos y pruebas rápidas

## Gráficos

**Contrato.** Un bloque `chart` lo validan la interfaz (`services/chartspec.js`) y el backend (`viz/schema.py`). Los dos pasan los mismos casos (`tests/fixtures/viz/contrato.json`). Solo se repara la sintaxis: vallas, comas de más, comentarios y nombres de Chart.js. Una cifra nunca se convierte ni se rellena.

**Datos.** Con `source` el modelo declara archivo, columnas y agregación. `viz/databridge.py` escribe el SQL y lo ejecuta con la consulta de solo lectura que ya existía. Una segunda consulta, sin agrupar, tiene que dar el mismo total. Si no cuadra, no hay gráfico. Nada se lee hasta que la persona pulsa «Cargar datos».

**Selección enlazada.** Los gráficos de un mismo mensaje que comparten archivo y filtros se agregan una vez por pares de columnas (`/api/viz/cube`, 5.000 combinaciones como máximo). Después, mover la selección no vuelve a leer el archivo. Entre gráficos sin origen se resalta la misma etiqueta.

**Ocultar nombres.** Cambia todas las etiquetas y nombres de serie, y en los textos también correos, teléfonos, IBAN, documentos e IP. No intenta adivinar cuáles son personas. Un nombre que solo aparezca en el título no se detecta: revísalo antes de compartir.

**Animaciones.** `viz/motion.js` calcula cada fotograma como una lista de trazos y `MotionBlock.jsx` los pinta. Las fórmulas las lee un intérprete propio, sin `eval`. No arrancan solas; en pausa, al terminar o fuera de la vista no queda ningún temporizador. Mientras el modelo escribe se pinta a 30 fps como mucho.

**Medido en Linux.** Un CSV de un millón de filas: 0,98 s para el gráfico y 1,23 s para la selección enlazada. Calcular un fotograma cuesta entre 0,02 y 1,8 ms según el concepto; no incluye pintarlo.

| Ruta | Qué hace |
|---|---|
| `POST /api/viz/resolve` | calcula los datos de un gráfico con `source` |
| `POST /api/viz/cube` | agregados para la selección enlazada |
| `POST /api/viz/edit` | cambia un gráfico con una frase; no guarda nada |
| `POST /api/viz/export` | pptx, xlsx, docx, csv o py; con origen recalcula y no usa las cifras del cliente |
| `POST /api/viz/image` | guarda en Descargas el PNG que dibuja la interfaz (app de escritorio) |
| `POST /api/viz/pin` | crea un artefacto |

## TurboTest

`andromeda test fast` decide qué repetir por lo que cada archivo de pruebas usó la última vez que pasó: código ejecutado, archivos leídos, carpetas recorridas y todo lo que importa, directa o indirectamente. De lo importado sin ejecutar cuenta lo que hay fuera de las funciones y las funciones que se llaman al importar. Lo anota `tests/_turbotest.py` con `sys.monitoring` (Python 3.12 o posterior; con uno anterior se ejecuta todo). No hace falta git.

- La primera vez no hay anotaciones: `andromeda test parallel`.
- Un fallo se repite solo, sin otras pruebas a la vez. Si entonces pasa, se lista como inestable.
- Una prueba que lanza otro proceso de Python se repite con cualquier cambio del código, porque lo que hace el hijo no se mide.
- Límite: un valor calculado una vez por proceso y guardado en caché se anota solo en la primera prueba que lo pidió. Antes de entregar, `full`.
- `pr --base ../carpeta-anterior` exige además que el 80 % de las líneas nuevas esté probado.

**Medido en Linux con 4 núcleos**

| Caso | Archivos de 993 | Tiempo |
|---|---|---|
| Batería completa (11.672 pruebas) | 993 | 9 min |
| Cambiar el cuerpo de una función del backend | unos 135 a 255 | unos 4 min |
| Cambiar algo fuera de las funciones (una constante, un import) | unos 235 a 530 | no medido |
| Interfaz (1.169 pruebas) | aparte | 10 s |

Las 111 que lanzan otro proceso están siempre en la cuenta. Los archivos de la segunda y la tercera fila salen de ocho módulos elegidos al azar.

**¿Se salta fallos?** Se rompieron a propósito 12 funciones de 12 módulos y se ejecutó todo: fallaron 393 archivos de pruebas. La primera versión se saltaba 150, porque no seguía las funciones que se ejecutan al importar. Corregida, elige 392. El que falta es `test_lote_g_1_2`, que falla por carga con o sin las roturas y pasa a solas. Es una sola tanda de roturas: antes de entregar, ejecuta `full`.

