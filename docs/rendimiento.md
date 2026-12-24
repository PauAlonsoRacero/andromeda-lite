# Rendimiento y motor de contexto

## Qué decía el diagnóstico

Sesión de unos 17 minutos con nemotron-3.5-lightning:30b en un M4 Max de 48 GB, 33 llamadas al modelo:

| Dato | Valor |
|---|---|
| Tokens de prompt | 666.399 |
| Servidos desde la caché | 325.384 (49 %) |
| Tiempo releyendo contexto | 255 s |
| Tiempo escribiendo | 363 s |
| Interfaz | unos 60 fps, sin parones |

El modelo no iba lento: el 41 % de su tiempo releía. Ollama reutiliza lo leído mientras el principio del prompt sea idéntico, y en los modelos híbridos como este solo puede retomar en unos pocos puntos guardados.

## Causas y arreglos

| Causa | Arreglo |
|---|---|
| El plan se pegaba al final de cada petición y se quitaba en la siguiente | Se añade una vez y se queda; se repite solo si cambia o quedó lejos |
| Al rozar la ventana se limpiaba una copia: cada paso repetía la limpieza y releía la tarea | La limpieza se guarda en la tarea |
| El tamaño del prompt se sobrestimaba y se limpiaba antes de tiempo | Se usa la medida real de la petición anterior |
| Las herramientas pasaban de completas a compactas o cambiaban de orden entre pasos | Forma y orden fijos por conversación; lo nuevo va detrás |
| Usar una herramienta no listada la añadía al principio del prompt | Funciona igual, sin añadirla |
| El último paso quitaba las herramientas | Se mantienen y sus llamadas se descartan; si no responde con texto, se repite sin ellas |
| Las indicaciones de cada mensaje iban delante del historial | Van justo antes del mensaje. Se apaga con `ANDROMEDA_TURN_TAIL=0` |

## Antes y después

`python scripts/perf_prefijo.py --ctx N` ejecuta el camino real de Code con un modelo de guion y aplica las reglas de caché de Ollama. Dos turnos de 25 pasos como máximo.

| Contexto | Releídos antes | Releídos ahora | Diferencia |
|---|---|---|---|
| 32.768 | 163.642 | 75.760 | -54 % |
| 65.536 | 153.844 | 61.365 | -60 % |
| 196.608 | 98.247 | 67.579 | -31 % |

Lo que queda es casi todo texto nuevo, que hay que leer una vez. Son tokens estimados: sirven para comparar versiones, no para predecir segundos.

## Motor de contexto

- `stable_prefix_builder`: JSON con claves ordenadas y huella del prefijo.
- `reversible_offload`: por encima de 4 KB, el resultado entero a `.andromeda/scratch/<turno>/` y un extracto de hasta 4 KB en el contexto. Se recupera por partes con `read_tool_result`. Páginas y documentos dejan un extracto mayor, según la ventana. No se vuelcan las lecturas de archivos, que ya están en disco, ni los errores.
- `task_recitation` (`TaskRecitation`): a partir del paso 9, `task_plan.md` y `findings.md`, y el estado al final del contexto cada 8 pasos o cuando cambia el plan.
- Sin secretos, sin seguir enlaces, con purga a los 7 días o 50 MB por carpeta, y nada en incógnito. Lo que vino de fuera sigue marcado como dato al releerlo.

## App

- La interfaz pide novedades y la respuesta espera hasta 2 s a que las haya, en vez de preguntar cada 140 ms. Con más de dos chats a la vez vuelve al sondeo corto.
- `git status` y la lista de worktrees salen del bucle principal (0,3 s de parón medidos).

## Sin tocar

- El modelo de búsqueda (1,2 GB) sigue 30 minutos en memoria. Descargarlo antes liberaría sitio para la caché, pero cada búsqueda tendría que cargarlo; hay que medirlo en el Mac.

## Sin probar

El Mac y WKWebView, Windows, Ollama y un modelo real.
