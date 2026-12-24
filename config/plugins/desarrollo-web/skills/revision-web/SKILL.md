---
name: revision-web
description: "Auditar una página o aplicación web ya hecha: errores de JavaScript, accesibilidad, responsive, rendimiento y SEO básico. Úsala cuando pidan auditar una web ya hecha (Lighthouse, accesibilidad, SEO, consola)."
license: MIT
metadata:
  andromeda-triggers: auditoría de página web lighthouse accesibilidad seo errores de consola del navegador web lenta
  andromeda-display-name: Revisión de una web
  andromeda-modes: chat, code
  andromeda-plugin: desarrollo-web
---
Lee el archivo completo antes de opinar. Revisa por este orden y da la línea de cada problema:
1. **Errores que rompen**: JavaScript con errores de sintaxis, recursos que no existen, formularios que no envían.
2. **Accesibilidad**: contraste, `alt`, etiquetas de formulario, orden de foco, `lang`.
3. **Responsive**: `viewport`, `@media`, desbordes horizontales, textos diminutos.
4. **Rendimiento**: imágenes enormes, scripts bloqueantes, CSS sin usar evidente.
5. **SEO básico**: `title`, `meta description`, títulos en orden.
Para cada hallazgo: gravedad, ubicación, por qué importa y el cambio exacto. Si te lo piden, aplica los cambios con `edit_file` y vuelve a revisar.

## Cuándo no usarla
Si la página aún no existe o se pide un diseño nuevo desde cero.

## Formato de salida
Lista de hallazgos con severidad, ubicación y arreglo propuesto.

## Verificación
Cada hallazgo debe poder reproducirse en la página mostrada; descarta los que no tengan evidencia.
