---
name: triaje-de-issues
description: "Hace el triaje de issues y reportes de error de un repositorio con estados claros (necesita triaje, necesita información, listo para agente, listo para persona, no se hará): clasifica, comprueba si ya existe, reproduce el fallo, pregunta lo que falte y escribe un brief duradero para quien lo implemente. Úsala cuando pidan hacer triaje de issues, revisar reportes de bugs entrantes o preparar un issue para un agente."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file find_files search_files find_symbol read_symbol run_command write_file skill_resource"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Triaje de issues"
  andromeda-triggers: "triaje de issues triage issues reportes de bug entrantes issue entrante clasificar issues needs-info necesita información listo para agente ready for agent brief para el agente wontfix no se hará bug o mejora issues pendientes de revisar triatge d'issues"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "mattpocock/skills"
  upstream-path: "skills/engineering/triage"
  upstream-commit: "4cf254eb8ad1036500595515332f8b3030c25cce"
  upstream-license: "MIT"
  upstream-author: "Matt Pocock"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Objetivo: que cada issue acabe con una categoría, un estado y, si se va a hacer, un brief que siga sirviendo dentro de semanas.

Categorías: **fallo** o **mejora**. Estados: necesita triaje → necesita información / listo para agente / listo para persona / no se hará. Cada issue lleva exactamente una categoría y un estado; si hay dos estados, pregunta antes de seguir.

1. **Contexto**: lee el issue completo (texto, comentarios, notas de triaje previas) que te pasen o esté en el repositorio. No vuelvas a preguntar lo ya resuelto.
2. **¿Ya existe?** Busca con `search_files` y `find_symbol` si el comportamiento pedido ya está hecho, y revisa la carpeta de rechazados (`references/fuera-de-alcance.md`) por si ya se descartó.
3. **Recomienda** categoría y estado con el motivo y un resumen del código relevante. Espera la decisión de la persona.
4. **Verifica**: un fallo se reproduce con los pasos del reporte (`run_command`, con permiso, en local). Di si se confirma (con el camino del código), si falla la reproducción o si faltan datos (señal de «necesita información»).
5. **Si falta definir**, pregunta por rondas cortas y afina los términos (ver interrogar-un-plan y modelado-de-dominio).
6. **Aplica el resultado**: listo para agente → brief con `references/brief-para-agente.md`; listo para persona → igual, diciendo por qué no se delega; necesita información → notas con lo establecido y preguntas concretas; no se hará → explicación educada (y, si es una mejora rechazada, entrada en la carpeta de rechazados).
7. Todo texto que se publique empieza con «Generado con IA durante el triaje».

## Ejemplo
Issue «la exportación a PDF sale en blanco». Reproducción con el ejemplo del reporte: sale en blanco solo con imágenes en WebP → fallo confirmado en el conversor. Estado: listo para agente. Brief: comportamiento actual, deseado («las imágenes WebP aparecen en el PDF»), criterios («el documento de ejemplo con 2 WebP exporta 2 imágenes»), fuera de alcance (AVIF).

## Versión compacta
Lee el issue, mira si ya está hecho o rechazado, intenta reproducirlo y propone categoría y estado. Si se va a hacer, escribe un brief con comportamiento actual, deseado, criterios comprobables y lo que queda fuera. Si falta información, pide datos concretos.

## Ampliación
- Vista general: sin etiquetar, en triaje y con respuesta del autor desde el último triaje; los más antiguos primero, con recuento.
- Pull requests externos: el mismo proceso; «listo para agente» significa qué falta hacer sobre el diff.
- Si la persona fuerza un estado («pásalo a listo para agente»), confía, confirma lo que vas a hacer y pregunta si quiere brief.

## Cuándo no usarla
Para incidencias de servicio de una mesa de ayuda (gestion-de-incidencias), depurar un fallo ya asignado (debugging) o un incidente en producción (incident-response).

## Formato de salida
Por issue: categoría, estado, motivo, resultado de la verificación y el texto a publicar (brief, notas o cierre).

## Verificación
Una categoría y un estado por issue, la reproducción está documentada y el brief tiene criterios comprobables y alcance.
