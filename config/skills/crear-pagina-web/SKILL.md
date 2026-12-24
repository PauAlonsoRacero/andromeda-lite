---
name: crear-pagina-web
description: 'Crea páginas web estáticas accesibles siguiendo plan, revisión, construcción y crítica, sin CDN ni recursos externos, a partir de una especificación JSON (WebSpec). Úsala cuando pidan una página web, una landing o un sitio sencillo / use when building a web page.'
license: MIT
metadata:
  andromeda-triggers: página web landing sitio web web estática html css web page website landing page
---
# Crear una página web

Proceso: **plan → revisión → construcción → crítica**.
1. Plan: emite SOLO un WebSpec:
```json
{
 "brief": "Página informativa de un taller de cerámica",
 "audiencia": "Personas sin experiencia previa",
 "tokens": {
  "paleta": [
   {
    "nombre": "fondo",
    "hex": "#ffffff"
   },
   {
    "nombre": "texto",
    "hex": "#1f2937"
   },
   {
    "nombre": "primario",
    "hex": "#1d4ed8"
   },
   {
    "nombre": "suave",
    "hex": "#f3f4f6"
   }
  ],
  "tipografia": {
   "titulos": "system-ui",
   "cuerpo": "system-ui",
   "escala": 1.25
  },
  "espaciado": 1
 },
 "layout": {
  "concepto": "Taller local con clases en grupos pequeños",
  "wireframe_ascii": "[hero]\n[text]",
  "alineacion": "izquierda"
 },
 "paginas": [
  {
   "ruta": "index.html",
   "titulo": "Taller de cerámica",
   "secciones": [
    {
     "componente": "hero",
     "contenido": {
      "titulo": "Taller de cerámica",
      "subtitulo": "Modela tu primera pieza a mano."
     }
    },
    {
     "componente": "text",
     "contenido": {
      "titulo": "Materiales",
      "texto": "El barro y la cocción están incluidos."
     }
    }
   ]
  }
 ],
 "accesibilidad": {
  "lang": "es"
 }
}
```
Componentes: header, hero, grid, cards, form, text, footer.
2. Revisión: Andromeda te devuelve el plan; señala lo genérico y propone cambios `{ruta, valor}` (se aplican una vez).
3. Construcción y crítica: el comprobador mira lang, viewport, un h1, jerarquía, alt, contraste ≥ 4,5, foco visible,
movimiento reducido y < 500 KB. Corrige lo que señale.

## Reglas de calidad
1. Texto específico para la audiencia: nada de «Bienvenido a nuestra web».
2. Un solo h1; secciones con h2; formularios con etiqueta en cada campo.
3. Sin recursos externos (fuentes, imágenes, scripts): solo rutas relativas.

## Errores típicos
- Paleta sin contraste suficiente (gris claro sobre blanco).
- Diez secciones de relleno en vez de tres útiles.
- Imágenes de internet (`https://…`): no se cargan y se rechazan.
- Pegar HTML en el contenido: se escapa y aparece como texto.

## Ejemplo mínimo
Petición: «landing para un curso de redes».
```json
{"brief": "Landing del curso de redes", "audiencia": "estudiantes de ASIR",
 "tokens": {"paleta": [{"nombre": "fondo", "hex": "#ffffff"}, {"nombre": "texto", "hex": "#111827"},
            {"nombre": "primario", "hex": "#1d4ed8"}, {"nombre": "suave", "hex": "#eef2ff"}], "tipografia": {"escala": 1.25}},
 "layout": {"concepto": "directo", "alineacion": "centro"},
 "paginas": [{"ruta": "index.html", "titulo": "Curso de redes", "secciones": [
   {"componente": "hero", "contenido": {"titulo": "Subredes sin miedo", "subtitulo": "8 semanas, prácticas reales"}},
   {"componente": "form", "contenido": {"titulo": "Apúntate", "campos": [{"etiqueta": "Email", "nombre": "email", "tipo": "email"}]}}]}],
 "accesibilidad": {"lang": "es"}}
```
Checklist ampliada: [references/checklist.md](references/checklist.md)

## Cuándo no usarla
Si piden un diseño o maqueta para revisar en lugar de una página funcional, o una aplicación con servidor.

## Formato de salida
Un único archivo HTML autocontenido, sin dependencias de red.

## Verificación
Para comprobar la entrega, prioriza la acción principal y el recorrido con teclado. Si dispones de una vista real, prueba el ancho estrecho, el ancho de escritorio y el movimiento reducido.

Si el caso exige profundizar en «Revisión visual y de interacción», tras activar la skill con `use_skill`, llama a `skill_resource` con `name="crear-pagina-web"` y `file="references/adaptacion.md"`. Para contrastar la regla, carga `assets/adaptacion.json` con la misma herramienta, calcula el resultado y compáralo con `expected`. Es un caso sintético. Repite la comprobación con el material real y señala cualquier limitación.

Comprueba los recursos locales y el contraste. Si no hay navegador, indica qué queda sin probar.

## Entrega

La especificación es interna. Si el usuario pide una explicación, responde en el chat sin generar archivos. Para una entrega, comprueba los requisitos antes de construirla y confirma el resultado del generador antes de anunciar la descarga. Si falla, indica el motivo sin simular un enlace.

Ejemplo reproducible en `examples/entrega.json`. Verifica el título, la navegación con teclado y los enlaces locales desde index.html.
