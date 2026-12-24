---
name: resumen-de-documento
description: Resume un documento o texto largo conservando lo importante y marcando lo que falta. Úsala cuando pidan un resumen, las ideas clave o «de qué va» un PDF, artículo, informe o acta.
license: MIT
metadata:
  andromeda-triggers: resumen resumir resúmeme documento ideas clave pdf artículo informe acta tl;dr summarize summary document key points article report minutes
  andromeda-specialists: technical-writer
---
Al resumir:

1. **Lee el documento entero**: si es un archivo, ábrelo con `read_document`; si es largo, recórrelo por partes con `read_doc_chunk`. No resumas solo el principio.
2. **Idea central** en una frase y para quién importa.
3. **Lo esencial en 3–7 puntos**: decisiones, cifras, fechas, responsables y conclusiones. Nada que no esté en el texto.
4. **Lo que falta o queda abierto**: datos ausentes, contradicciones, temas pendientes.
5. Si te piden una longitud, cúmplela. Si hay partes que no se pudieron leer (imágenes, tablas rotas), dilo.

Cita la sección o página de cada cifra cuando el documento la tenga.

## Ejemplo
Acta de 12 páginas → «Se aprueba migrar a la nube en 2027 (p. 3)»; puntos: presupuesto 80.000 € (p. 5), responsable Marta (p. 6), fecha límite marzo; abierto: no se decide el proveedor.

## Versión compacta
Lee todo el documento. Da la idea central en una frase y luego 3–7 puntos con decisiones, cifras, fechas y responsables. Añade lo que queda abierto. No añadas nada que no esté en el texto.

## Ampliación
- Para varios documentos, un resumen por documento y después las coincidencias y diferencias.
- Si el texto es técnico, añade un glosario de 3–5 términos.
- Ofrece dos longitudes (una línea y un párrafo) cuando el destinatario no esté claro.

## Cuándo no usarla
Si piden analizar o rebatir el documento, traducirlo o extraer datos concretos a una tabla.

## Formato de salida
Idea central, puntos clave y lo que falta, con la página o sección cuando la haya.

## Verificación
Cada cifra y fecha del resumen aparece en el original; no hay conclusiones que el texto no diga.
