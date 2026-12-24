---
name: accesibilidad-web
description: "Revisa y corrige la accesibilidad de una página o componente web según WCAG 2.2 AA: auditoría automática si las herramientas ya están, pruebas manuales con teclado, lector de pantalla y contraste, y arreglos en el código con su comprobación. Úsala cuando pidan revisar o arreglar la accesibilidad de una web, cumplir WCAG o preparar una auditoría de accesibilidad."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file find_files search_files edit_file run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Accesibilidad web (WCAG 2.2 AA)"
  andromeda-triggers: "WCAG WCAG 2.2 a11y lector de pantalla contraste navegación con teclado aria etiquetas alt axe pa11y accessibility audit screen reader keyboard navigation accessibilitat accesibilidad de la página"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "addyosmani/agent-skills"
  upstream-path: "skills/accessibility-engineering"
  upstream-commit: "57d90c8b288b6d87787e6451f24af6e095ef4488"
  upstream-license: "MIT"
  upstream-author: "Addy Osmani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Objetivo: que cualquier persona pueda usar la página con teclado, lector de pantalla y ampliación, cumpliendo WCAG 2.2 AA.

1. **Alcance**: qué páginas o componentes y qué flujos (alta, compra, formulario). Localiza el código con `find_files`.
2. **Auditoría automática** si el proyecto ya tiene axe o pa11y (`run_command`, con permiso; instalar algo necesita red y permiso). Lo automático encuentra un tercio de los problemas: no basta.
3. **Pruebas manuales**:
   - **Teclado**: todo se alcanza con Tab en orden lógico, el foco se ve, no hay trampas de foco, Esc cierra diálogos.
   - **Lector de pantalla**: cada control tiene nombre (etiqueta, texto o aria-label), imágenes con alt útil o vacío si son decorativas, encabezados en orden, cambios de estado anunciados.
   - **Contraste**: 4,5:1 en texto normal y 3:1 en texto grande y elementos de interfaz.
   - **Ampliación**: al 200 % y a 320 px de ancho no se pierde contenido.
   - **Formularios**: errores en texto, asociados al campo, sin depender solo del color.
4. **Arreglos**: primero HTML semántico (button, label, nav), después ARIA solo si hace falta. Aplica con `edit_file`.
5. **Comprueba** cada arreglo repitiendo la prueba que lo detectó.

## Ejemplo
Botón «icono de papelera» hecho con div: no se alcanza con Tab ni tiene nombre → cambiarlo por `<button aria-label="Eliminar factura">`; foco visible; Tab lo alcanza y el lector dice «Eliminar factura, botón».

## Versión compacta
Prueba con teclado (todo alcanzable, foco visible), revisa nombres de controles y textos alternativos, contraste 4,5:1 y errores de formulario en texto. Arregla con HTML semántico antes que con ARIA y vuelve a probar.

## Ampliación
- Componentes complejos (pestañas, menús, combobox): sigue los patrones de ARIA de cada uno, incluidas las teclas de flecha.
- Movimiento: respeta la preferencia de reducir animaciones.
- Añade una prueba automática de accesibilidad al conjunto de tests para que no vuelva.
- Criterios nuevos de 2.2: tamaño mínimo de objetivo (24 × 24 px) y foco no tapado por cabeceras fijas.

## Cuándo no usarla
Para una auditoría general de rendimiento, SEO y consola (revision-web) o una opinión de diseño visual (critica-de-diseno).

## Formato de salida
Tabla problema | criterio WCAG | dónde | arreglo | comprobado, y lo que no se pudo probar.

## Verificación
Cada problema cita su criterio WCAG y cada arreglo se volvió a probar con el mismo método que lo encontró.
