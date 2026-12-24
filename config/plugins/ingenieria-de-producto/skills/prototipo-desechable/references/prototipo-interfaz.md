# Prototipo de interfaz

Varias variantes RADICALMENTE distintas en una misma vista, con un selector para pasar de una a otra. La persona compara, elige una (o roba partes de varias) y el resto se tira.

## Dos formas (prefiere la A)
- **A. Ajuste de una pantalla existente**: las variantes se muestran sobre la pantalla real (cabecera, menú, datos y densidad reales), por ejemplo con un parámetro de variante en la URL o un selector. Una variante aislada en el vacío siempre parece bien.
- **B. Pantalla nueva**: solo si no tiene casa cercana. En Andromeda, una página interactiva con una barra fija abajo para cambiar de variante.

## Reglas
- 3–5 variantes que difieran en ESTRUCTURA (disposición, jerarquía, flujo), no en colores.
- Mismos datos en todas; mejor datos de ejemplo reales del proyecto que texto de relleno.
- Nombre corto y descriptivo para cada variante («lista densa», «tarjetas por estado», «tabla con filtros»).
- El selector muestra el nombre de la variante activa.
- Sin pulido: lo justo para juzgar la forma.

## Cómo pedir la decisión
Tras enseñarlas: «¿Cuál se acerca más? ¿Qué te llevarías de las otras?». Anota la elección y las piezas robadas; esa nota es el resultado del prototipo.

## Restricciones de las páginas de Andromeda
- Sin scripts ni fuentes externas; cambia de variante ocultando y mostrando bloques (atributo hidden), no reescribiendo HTML.
- Pasa artifact_check para ver contraste y texto recortado en cada variante.
