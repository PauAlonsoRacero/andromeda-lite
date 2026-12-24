---
name: rgpd-lopdgdd
description: "Orienta el cumplimiento del RGPD y la LOPDGDD española en un tratamiento o un proyecto: base jurídica, información, minimización, registro de actividades, EIPD, DPD, encargados, transferencias, derechos con plazo de un mes y brechas en 72 horas, sin sustituir asesoría jurídica. Úsala cuando pidan revisar protección de datos, RGPD, LOPDGDD, una cláusula informativa o una EIPD."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file search_files write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "RGPD y LOPDGDD"
  andromeda-triggers: "rgpd gdpr lopdgdd protección de datos datos personales aepd eipd dpia evaluación de impacto videovigilancia cumple el rgpd gdpr compliance registro de actividades de tratamiento base jurídica cláusula informativa privacidad dpd dpo derechos arco protecció de dades"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "ra-qm-team/skills/gdpr-dsgvo-expert"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Orientativo: no sustituye a un DPD ni a un abogado. Cita el artículo cuando afirmes una obligación.

1. **Mapa del tratamiento**: qué datos, de quién, para qué, de dónde vienen, dónde se guardan, quién accede, cuánto tiempo y a quién se ceden. ¿Hay categorías especiales (art. 9: salud, biometría…) o menores?
2. **Base jurídica** (art. 6) por finalidad: consentimiento, contrato, obligación legal, interés vital, interés público o interés legítimo (con ponderación). En España, el consentimiento propio de un menor vale desde los 14 años (art. 7 LOPDGDD).
3. **Principios** (art. 5): minimización, limitación de finalidad y de plazo, exactitud, integridad y confidencialidad, responsabilidad proactiva.
4. **Información** (arts. 13 y 14) por capas (art. 11 LOPDGDD): responsable, finalidad, base, destinatarios, derechos y dónde ampliar.
5. **Registro de actividades** (art. 30) y **encargados** con contrato (art. 28). Transferencias fuera del EEE: adecuación o garantías (art. 46).
6. **EIPD** (art. 35) si hay alto riesgo: perfilado a gran escala, categorías especiales a gran escala, vigilancia sistemática o lo que figure en las listas de la AEPD. Contenido: descripción, necesidad y proporcionalidad, riesgos y medidas.
7. **Derechos** (arts. 15 a 22): acceso, rectificación, supresión, oposición, limitación y portabilidad; respuesta en un mes, ampliable dos más si es complejo (art. 12.3).
8. **Seguridad y brechas** (arts. 32 a 34): medidas según el riesgo; brecha → notificar a la AEPD en 72 horas salvo que sea improbable que haya riesgo; registro interno siempre.
9. **Código**: con `search_files`, busca datos personales en registros, analítica sin consentimiento, plazos de borrado ausentes y datos en claro.

## Ejemplo
Formulario de preinscripción de un centro educativo: base jurídica según el centro (misión de interés público en uno público); alumnos menores de 14 → consentimiento de los tutores cuando se pida; el centro debe tener DPD (art. 34 LOPDGDD).

## Cuándo no usarla
Para revisar un contrato en general (revisión de contrato) o la seguridad de sistemas públicos (cumplimiento ENS).

## Formato de salida
Tabla requisito | artículo | estado (cumple / falta / revisar) | acción, y los textos propuestos.

## Verificación
Cada obligación cita su artículo, cada finalidad tiene base jurídica y los plazos (un mes, 72 horas) son los legales.
