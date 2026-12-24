---
name: diseno-web
description: "Crear páginas web y componentes con un diseño cuidado, responsive y accesible, sin plantillas genéricas. Úsala cuando pidan crear o rediseñar una página o un componente web."
license: MIT
metadata:
  andromeda-triggers: página web landing web html css diseño responsive tienda portfolio interfaz bonita profesional maqueta
  andromeda-display-name: Diseño web con intención
  andromeda-modes: chat, code
  andromeda-plugin: desarrollo-web
---
Antes de escribir código decide y escribe en una línea: público, tono (sobrio, editorial, técnico, lúdico…), paleta de 3–5 colores con sus variables CSS y una tipografía de títulos y otra de texto. Evita el aspecto «plantilla»: nada de gradientes morados por defecto ni tarjetas idénticas sin jerarquía.

Estructura obligatoria:
- `<!DOCTYPE html>`, `<html lang>` en el idioma del usuario, `<meta name="viewport">`, `<title>` real.
- Etiquetas semánticas (`header`, `nav`, `main`, `section`, `footer`), un solo `h1`, jerarquía de títulos sin saltos.
- `:root` con variables de color, espacio y radio; `@media` para móvil (≤ 640 px) y escritorio; nada de anchos fijos en px para el contenido.
- Contenido REAL y coherente con el encargo (nombres, precios, textos). Prohibido «Product 1», lorem ipsum o imágenes de servicios de relleno: usa SVG en línea, emojis o degradados CSS.
- Accesibilidad: contraste ≥ 4,5:1, `alt` en imágenes, foco visible, botones con texto.

JavaScript: dentro de `<script>` al final del `body`; usa `addEventListener`, nada de `onclick` en el HTML. Revisa que cada plantilla `` `…${x}…` `` se cierra con el mismo carácter con el que se abre. Si hay carrito o formulario, que funcione de verdad (añadir, quitar, total, guardar en `localStorage`).

Al terminar: lee los AVISOS DE CALIDAD de `write_file` y corrígelos con `edit_file` antes de responder. Si tienes el conector de navegador, abre la página y comprueba que no hay errores en la consola.

## Cuándo no usarla
Si piden solo arreglar un error o revisar código ya hecho.

## Formato de salida
Decisiones de diseño (tipografía, color, espaciado) y el HTML/CSS resultante.

## Verificación
Revisa contraste, versión móvil y que no hay dependencias de red ni errores de consola.
