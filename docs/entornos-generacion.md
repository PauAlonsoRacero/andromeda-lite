# Entornos: generación

## Pedir crea

Antes, lo que se pedía en un entorno pasaba por el bucle general del agente: el modelo debía decidir usar una herramienta y muchos contestaban con texto. Ahora la petición va a `artifacts/gen/`, donde **la respuesta del modelo es el contenido**.

- Cada tipo tiene su receta: Markdown para documentos, HTML para páginas y JSON con esquema para presentaciones, hojas, datos, diseños y pizarras. El código coloca, calcula y valida; el modelo no pone coordenadas ni identificadores.
- Si la respuesta no vale, se repite con el error concreto, tres intentos como máximo. Hasta que hay un resultado válido no se guarda nada. Si no lo hay, se dice.
- Un resultado es una sola revisión: un «Deshacer» lo quita entero.
- Editar toca solo lo pedido. Una página se cambia por fragmentos; una respuesta cortada nunca sustituye una página que ya existe.
- Datos sin archivo: se crea un CSV de ejemplo con otro nombre si ya había uno, y se avisa de que son datos inventados.
- Una pregunta («¿cuánto suma?») se contesta sin tocar el artefacto.
- El modelo no usa herramientas ni red. El contenido del artefacto y los adjuntos van delimitados como datos.

El modelo lo elige el servidor (el que esté en uso, o uno local instalado) salvo que se haya fijado uno a mano.

## Diseño común

Los siete entornos comparten `artifacts/shared/`: una barra superior (volver, chat, título, deshacer, vista, exportar), el lienzo y **una** barra inferior con las herramientas del tipo y «Pregunta a Andromeda», que abre la caja para escribir el cambio. Nunca hay dos cajas a la vez. Al abrir uno nuevo está vacío, con cuatro plantillas (28 en total, en `artifacts/samples.py`).

En ventana estrecha el chat empieza cerrado y las barras se quedan en iconos.

## API nueva

- `POST /api/art2/{id}/generate`: `{ask, model?, selection?, files?, rename?, incognito?}`. Eventos SSE `phase`, `delta`, `text` y un único `done` o `error`. Cerrar la conexión cancela. 403 en incógnito.
- `GET /api/art2/samples?type=&lang=` y `POST /api/art2/{id}/sample`.

El chat principal puede usar `/generate` para su «Crear».

## Animación al crear

Lo recién creado entra en el lienzo con `services/pixelWipe.js`, la misma pieza que usa el chat. Al retocar no se usa. Con las animaciones apagadas o movimiento reducido no hace nada.

## Límites

- Los textos de las plantillas están en español e inglés; en los otros cuatro idiomas salen en inglés. La interfaz está en los seis.
- El documento no tiene bloque de cita: una cita se guarda como párrafo en cursiva.
- La página es la petición más lenta: escribe el HTML entero.
