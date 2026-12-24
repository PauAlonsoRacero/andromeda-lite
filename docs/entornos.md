# Entornos de Andromeda 1.2

Editar el proyecto entero, crear solo con tus archivos, el modo diseño, el panel «Crear» e «Investigar». El resto está en [creación y revisión](entornos-revision.md), [temas y exportación](entornos-temas-y-exportacion.md), [generación](entornos-generacion.md) y [operaciones](entornos-operaciones.md).

## Proyecto entero y «Solo con mis fuentes»

| Pieza | Qué hace |
|---|---|
| `environments/whole_project_editor.py`, `artifacts/gen/whole.py` | «Más ejecutivo», «cambia el tono» o «traduce todo»: se reescriben los textos de todas las partes y no se toca ningún diseño. Es una sola revisión, con «Deshacer» |
| `environments/file_slicer.py` | De un PDF, Excel, Word, PowerPoint, CSV o texto entran solo las páginas, pestañas o apartados que hacen falta. Lo que queda fuera se dice |
| `environments/source_ground.py`, `artifacts/gen/grounded.py` | `source_grounded_only`: cada cifra se busca en los archivos y lleva `[ventas.xlsx!Enero!B4]`, `[informe.pdf p.3]` o `[DuckDB]`. Si no está, no sale |

## Direcciones, modo diseño y DESIGN.md

- **Tres direcciones** (paleta, letra y estructura) antes de decidir. Se dibujan con lo que hay abierto y se eligen con un clic. No usan el modelo.
- **Modo diseño** en presentaciones, diseño y página: se marca uno o varios elementos y se cambian texto, color, letra, márgenes, bordes o sombra. No hay ninguna llamada al modelo y no se guarda nada hasta pulsar «Guardar».
- **`DESIGN.md`** por proyecto (o por archivo, si no tiene proyecto): se genera, se edita y se puede exigir. `environments/design_system_guard.py` detecta los colores y tamaños que se salen y los lleva al más cercano de la guía.

## Panel «Crear a partir de esto»

El rayo de la barra de cualquier entorno. Lo abierto no cambia.

- **Resumen a dos voces**, de 2 a 8 minutos. El audio lo hacen las voces de este equipo (Piper, `say` en macOS, SAPI en Windows, espeak-ng en Linux). Sin voces, queda el guion y lo puede leer el navegador, solo con voces locales. No se usan voces en la nube, porque mandarían el texto fuera.
- **Calculadora, panel de datos, tarjetas y cuestionario**: páginas sin conexión. El modelo da datos y fórmulas como JSON; el HTML y el JavaScript son fijos. Una cifra que no está en el material se quita.
- **Foto de un boceto** a pizarra, diapositiva o app de varias pantallas. Pide un modelo con visión instalado; si no hay, se dice.

## «Investigar»

En el «+» del chat. Apagado de serie, porque busca en la web; se activa y se desactiva en el propio panel. No está en incógnito ni con «Sin red».

1. **Plan**: de 3 a 6 búsquedas. 2. **Lectura**: tres páginas por búsqueda, partidas en pasajes numerados. 3. **Huecos**: una ronda más si falta algo. 4. **Informe**: apartados, citas y un gráfico si hay una serie comparable.

**Redirigir en marcha** (`POST /api/research/{id}/steer`, en cualquier combinación):

| Campo | Efecto |
|---|---|
| `text` | Se rehace la cola de búsquedas: lo pendiente que ya no sirve se deja y lo leído se conserva. Si se estaba planificando o redactando, se corta |
| `hosts` | Solo se busca, se abre y se cita en esos dominios y sus subdominios. Lo leído fuera deja de contar. Lista vacía: cualquiera |
| `files` | Los archivos entran como fuentes, con su página o su celda |
| `write` | Escribe ya con lo que haya |

Con la investigación acabada o parada, lo mismo la continúa donde estaba. Cerrar el panel no la para. Si la app se cierra, se puede seguir después.

**Citas.** Un hallazgo solo entra si el pasaje existe y contiene sus cifras. Una frase del informe solo sale si tiene pasaje. Al pulsar el número se ve el pasaje con la frase marcada, y «Ver en la página» abre la web en ese punto (`#:~:text=`). «Abrir como documento» lo pasa al editor con los mismos enlaces.

Una frase que cita pero habla de otra cosa se quita, y de «A [1], lo que demuestra B» se queda A si B no lo dice nadie. Los hallazgos que el modelo se deja fuera se añaden con sus propias palabras. La publicidad se descarta si el modelo la reconoce.

**Lo que no se puede asegurar.** Se comprueba que las cifras estén en el pasaje y que la frase use sus palabras, no que diga exactamente lo mismo: para eso está la cita. Tampoco se juzga si una página es fiable: para eso están los dominios.

**Con un modelo real.** Probado con Qwen3 4B (Q4, solo CPU, unos 10 minutos) sobre cinco páginas escritas para la prueba, una en inglés y otra publicitaria. Leyó bien las fuentes y cambió de rumbo al pedírselo. Redactando adorna mucho: de ahí las reglas de arriba, que recortan frases y dejan a veces un texto seco. En la primera pasada tomó el anuncio («hasta el 99 %») por una fuente; el filtro de publicidad se añadió después y con el modelo real no se ha repetido.

**Topes por tanda**: 14 búsquedas, 24 páginas y 20 minutos. Cada indicación tuya da otra tanda si se habían gastado.

| Ruta | |
|---|---|
| `POST /api/research/start` | `{question, lang?, model?, hosts?, files?, plan?, budget?}`. Usa el motor nuevo |
| `GET /api/research/{id}/events` | SSE: el estado entero en cada cambio, hasta que acaba |
| `GET /api/research/recent`, `POST …/{id}/document`, `DELETE …/{id}` | Lista, documento y borrado |

`research/deep.py` se queda para los lotes (`/batch/*`) y para reanudar investigaciones guardadas por versiones anteriores.

## De paso

- Los enlaces de un documento se veían como `[texto](https://…)` en el editor. Ahora son enlaces, se abren en el navegador y se guardan igual.
- «Solo con mis fuentes» daba por buena una cifra parecida: un «300 %» inventado pasaba si en la fuente había un 2,742. El margen de redondeo de los porcentajes era cien veces mayor de lo debido.
