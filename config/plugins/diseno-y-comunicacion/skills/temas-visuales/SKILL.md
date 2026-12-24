---
name: temas-visuales
description: "Aplica un tema visual coherente (paleta con nombre y hex, pareja de fuentes del sistema y uso de cada color) a presentaciones, documentos, hojas y páginas de Andromeda: diez temas listos o uno nuevo a partir de una descripción, con contraste comprobado. Úsala cuando pidan aplicar un tema, cambiar los colores y las fuentes de una presentación o un documento, o crear un tema a medida."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "artifact_read artifact_patch artifact_check create_presentation create_document skill_resource"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Temas visuales"
  andromeda-triggers: "aplicar un tema tema visual temas de color paleta de colores paletas para el informe combinación de colores cambiar colores y fuentes estilo de la presentación tema para el documento theme apply theme color palette font pairing tema corporativo tema personalizado aplicar tema"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: texto escrito para Andromeda (licencia del proyecto)"
  andromeda-inspiration: "anthropics/skills, skills/theme-factory (Apache-2.0, Anthropic): colección de temas con paleta y tipografía aplicables a cualquier artefacto; texto propio"
---
Objetivo: un aspecto coherente en todo el artefacto, elegido por la persona y legible.

1. **Enseña los temas**: carga `references/temas.md` con `skill_resource` y muestra la lista corta (nombre, carácter, uso recomendado). Si el artefacto ya existe, léelo con `artifact_read` para sugerir 2–3 que encajen con su contenido.
2. **Pide la elección** y espera la confirmación. No apliques un tema sin que la persona lo elija.
3. **Aplica**: cada color tiene un papel (fondo, texto, acento principal, acento secundario). Úsalo siempre para lo mismo en todas las diapositivas, páginas u hojas. En artefactos existentes, cambia con `artifact_patch`; en documentos nuevos, pásalo a `create_presentation` o `create_document`.
4. **Fuentes**: solo pilas del sistema (las páginas de Andromeda no descargan fuentes). Cada tema trae la pila para titulares y para texto.
5. **Contraste**: texto normal ≥ 4,5:1 y texto grande ≥ 3:1 sobre su fondo. Compruébalo con `artifact_check`; si falla, oscurece o aclara el color del texto, no el tema entero.
6. **Tema nuevo** si ninguno encaja: sigue `references/crear-tema.md`, dale un nombre que describa su carácter y enséñalo antes de aplicarlo.

## Ejemplo
Presentación sobre resultados de una cooperativa agrícola → se sugieren «Huerta», «Arcilla» y «Lino». Elige «Huerta»: fondo hueso, texto verde pino, acento tomate solo en las cifras clave. `artifact_check` avisa de contraste bajo en las notas al pie → se oscurecen a gris pizarra.

## Versión compacta
Enseña los diez temas de `references/temas.md` y deja que la persona elija. Usa cada color siempre para lo mismo. Solo fuentes del sistema. Comprueba el contraste con `artifact_check` y corrige el texto que no se lea.

## Ampliación
- Para gráficos, deriva una serie de 4–6 colores del tema que se distingan también en escala de grises.
- Ofrece una variante oscura del tema invirtiendo fondo y texto y bajando la saturación de los acentos.
- Si la empresa tiene colores propios, crea el tema a partir de ellos y guárdalo como plantilla.

## Cuándo no usarla
Para definir un sistema de diseño completo con componentes (sistema-de-diseno), para dar una dirección visual original a una página (direccion-visual) o para revisar un diseño (critica-de-diseno).

## Formato de salida
Tema elegido con su tabla de colores y papeles, fuentes y lista de cambios aplicados.

## Verificación
La persona eligió el tema, cada color se usa para un solo papel y `artifact_check` no da errores de contraste.
