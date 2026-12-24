---
name: modelado-de-dominio
description: "Construye y afina el lenguaje del dominio de un proyecto mientras se diseña: cuestiona términos ambiguos, inventa escenarios límite, contrasta lo dicho con el código y deja el glosario y las decisiones de arquitectura (ADR) escritos en cuanto se aclaran. Úsala cuando haya que definir el vocabulario del negocio, escribir o corregir un glosario o registrar una decisión de arquitectura."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "find_files search_files read_file find_symbol read_symbol write_file edit_file skill_resource"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Modelado de dominio"
  andromeda-triggers: "modelado de dominio lenguaje del dominio lenguaje ubicuo términos del negocio mismo término glossary business terms vocabulario del dominio adr registro de decisión decisión de arquitectura domain model domain-driven ddd contexto delimitado bounded context model de domini"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "mattpocock/skills"
  upstream-path: "skills/engineering/domain-modeling"
  upstream-commit: "4cf254eb8ad1036500595515332f8b3030c25cce"
  upstream-license: "MIT"
  upstream-author: "Matt Pocock"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Objetivo: que una palabra signifique una sola cosa en la conversación, en el código y en los documentos. Es la disciplina activa: no basta con leer el glosario; se cambia cuando el modelo cambia.

1. **Localiza lo que hay**: busca GLOSSARY.md, un mapa de contextos y docs/adr/ con `find_files`. Si no existen, no los crees hasta tener algo que escribir.
2. **Contrasta con el glosario**: si la persona usa un término que choca con el glosario, dilo en el momento: «El glosario define "cancelación" como X y pareces decir Y. ¿Cuál es?».
3. **Afina lo difuso**: ante un término sobrecargado («cuenta», «usuario»), propone el canónico y pregunta: «¿cliente o usuario? Son cosas distintas».
4. **Escenarios límite**: inventa casos concretos que obliguen a decidir fronteras (¿un pedido se puede cancelar a medias?, ¿una factura sin pedido existe?).
5. **Contrasta con el código**: cuando la persona diga cómo funciona algo, compruébalo con `search_files`, `find_symbol` y `read_symbol`. Si el código dice otra cosa, enséñalo.
6. **Escribe en el momento**: cada término resuelto entra en el glosario con `edit_file` siguiendo `references/formato-glosario.md`. El glosario es solo glosario: nada de detalles de implementación.
7. **ADR con mesura**: propone uno solo si la decisión es difícil de revertir, sorprendería sin contexto y salió de una alternativa real. Formato en `references/formato-adr.md`.

## Ejemplo
La persona dice «cuando el cliente cancela, devolvemos el dinero». Pregunta: ¿cancelación total o también de una línea? El código (`read_symbol` de la función de cancelar pedido) solo cancela pedidos completos → se decide «Cancelación: anulación de un Pedido completo antes del envío; Evitar: baja, anulación parcial». Entra al glosario; no merece ADR (fácil de revertir).

## Versión compacta
Cuando aparezca un término ambiguo, pregunta qué significa exactamente y compruébalo en el código. Cuando quede claro, escríbelo en el glosario: término, definición de 1–2 frases y palabras a evitar. Propón un ADR solo para decisiones difíciles de revertir.

## Ampliación
- Varios contextos (pedidos, facturación…): un glosario por contexto y un mapa en la raíz; un mismo término puede significar cosas distintas en cada uno, y eso se escribe.
- Cuando una decisión cambia, nuevo ADR que cite el enfoque anterior en «Opciones consideradas».
- Usa los términos del glosario en nombres de código nuevos; señala los nombres antiguos que lo contradicen sin renombrarlos por tu cuenta.

## Cuándo no usarla
Para diseñar el esquema de base de datos (diseno-esquema-bd), mejorar la estructura del código (mejorar-arquitectura-del-codigo) o escribir documentación de producto (technical-writing).

## Formato de salida
Preguntas y escenarios planteados, términos resueltos (añadidos al glosario) y ADR propuesto o creado con su justificación.

## Verificación
Cada término nuevo tiene definición corta, palabras a evitar y coincide con el código o la discrepancia está señalada; los ADR cumplen los tres criterios.
