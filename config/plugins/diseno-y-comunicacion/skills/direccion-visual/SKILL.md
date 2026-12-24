---
name: direccion-visual
description: "Da a una página, un artefacto o una interfaz una dirección visual propia en lugar del aspecto genérico de plantilla: plan de color, tipografía y composición a partir del tema, revisión del plan contra el encargo, construcción con contención y autocrítica. Úsala cuando pidan que una página o un artefacto no parezca una plantilla, tenga personalidad o una estética distintiva."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "artifact_templates artifact_create artifact_read artifact_patch artifact_check read_image skill_resource"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Dirección visual propia"
  andromeda-triggers: "dirección visual estética distintiva que no parezca plantilla no parezca hecho por ia aspecto genérico personalidad visual identidad visual look and feel carácter propio art direction distinctive design not templated diseño con carácter direcció visual"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: texto escrito para Andromeda (licencia del proyecto)"
  andromeda-inspiration: "anthropics/skills, skills/frontend-design (Apache-2.0, Anthropic): diseño intencional que evita los rasgos por defecto de lo generado; texto propio"
---
Objetivo: que el resultado solo pudiera ser de este encargo. El aspecto «por defecto» no es neutro: delata que nadie decidió.

1. **Tema antes que estilo**: di en una línea de qué trata, para quién es y qué tiene que conseguir la página. Si el encargo no lo dice, propónlo y pide confirmación. Los materiales, el oficio y el vocabulario del tema son la fuente de las decisiones visuales.
2. **Plan breve** (antes de escribir HTML): 4–6 colores con nombre y hex, una o dos familias tipográficas con su papel, la composición en una frase y un boceto ASCII, y 2–3 principios propios de este encargo.
3. **Revisa el plan contra el encargo**: compáralo con la lista de rasgos por defecto de `references/senales-de-plantilla.md`. Si una parte saldría igual para cualquier encargo parecido, cámbiala y di qué cambiaste y por qué. Lo que el encargo fija manda siempre, aunque sea uno de esos rasgos.
4. **Construye** con `artifact_create` (mira antes `artifact_templates`). Las páginas de Andromeda no cargan nada de fuera: fuentes del sistema (pila de fuentes, sin servicios web de tipografías), sin scripts remotos y sin `innerHTML`.
5. **Contención**: gasta la audacia en un solo elemento memorable y deja lo demás tranquilo. Suelo de calidad sin anunciarlo: se adapta al móvil, foco de teclado visible, respeta «reducir movimiento», contraste suficiente.
6. **Autocrítica**: pasa `artifact_check` (contraste, texto recortado) y, si tienes una captura, mírala con `read_image`. Corrige con `artifact_patch`.
7. **Textos**: lee `references/textos-de-interfaz.md` antes de escribir botones, errores o estados vacíos.

## Ejemplo
Encargo: «página para una panadería de barrio con obrador propio». Tema: harina, horno de leña, horarios de hornada. Plan: fondo de papel de estraza, tinta marrón tostado, acento de corteza; una serif robusta para titulares; el horario de hornadas como elemento memorable en grande. Revisión: «tarjetas redondeadas con sombra» sale igual para cualquier negocio → se cambia por una lista tipo pizarra.

## Versión compacta
Di de qué trata la página y para quién. Elige 4–6 colores y una o dos fuentes del sistema que encajen con ese tema. Haz un solo elemento llamativo y deja el resto sencillo. Comprueba contraste y móvil con `artifact_check`. Nada de fuentes ni scripts externos.

## Ampliación
- Compara dos bocetos ASCII de composición antes de elegir; justifica la elección en una línea.
- Escala tipográfica explícita (por ejemplo 1,25) y líneas de menos de 80 caracteres.
- Movimiento: un único momento orquestado, nunca animaciones de entrada en cada sección.
- Cuida la especificidad del CSS: selectores de tipo y de clase que se anulan suelen romper márgenes entre secciones.

## Cuándo no usarla
Para una página sin requisitos estéticos (crear-pagina-web o diseno-web), para criticar un diseño que ya existe (critica-de-diseno) o para fijar un sistema de diseño de producto (sistema-de-diseno).

## Formato de salida
Plan (tema, paleta, tipografía, composición, principios), qué se cambió tras revisarlo y el artefacto creado.

## Verificación
El plan cita el tema del encargo, no quedan rasgos por defecto sin justificar, `artifact_check` pasa y no hay recursos externos.
