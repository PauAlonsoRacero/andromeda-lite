---
name: nis2-preparacion
description: "Evalúa si una organización entra en el ámbito de la Directiva NIS2 (entidad esencial o importante), qué medidas de gestión de riesgos del artículo 21 le faltan y qué plazos de notificación de incidentes aplican: alerta temprana en 24 horas, notificación en 72 horas e informe final en un mes. Úsala cuando pidan preparar el cumplimiento de NIS2, clasificar la entidad o montar el procedimiento de notificación de incidentes significativos."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Preparación para NIS2"
  andromeda-triggers: "nis2 nis 2 directiva nis2 entidad esencial entidad importante directiva ue 2022/2555 incidente significativo notificación de incidentes alerta temprana 24 horas csirt medidas del artículo 21 cadena de suministro responsabilidad de la dirección ciberseguridad directiva europea"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "ra-qm-team/skills/nis2-readiness"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Orientación para el responsable de cumplimiento; no es asesoría jurídica. Andromeda trabaja sin red: verifica la norma nacional de transposición vigente y la autoridad competente en la fuente oficial.

1. **Ámbito**: sector (anexos I y II), tamaño, servicios y Estados miembros; resultado: entidad esencial, importante o fuera de ámbito, con los hechos que lo justifican.
2. **Gobernanza** (art. 20): la dirección aprueba las medidas, las supervisa y se forma; deja constancia en acta.
3. **Medidas del artículo 21.2**: análisis de riesgos y política de seguridad, gestión de incidentes, continuidad y copias, cadena de suministro, desarrollo y adquisición seguros, evaluación de eficacia, higiene y formación, criptografía, control de acceso y gestión de activos, autenticación multifactor.
4. **Notificación** (art. 23): alerta temprana en 24 horas, notificación del incidente en 72 horas, informe final en un mes; define quién decide que un incidente es significativo y quién notifica.
5. **Proveedores**: requisitos de seguridad en contratos y revisión de los críticos.
6. **Brecha**: compara cada medida con la evidencia disponible.
7. Entrega con `write_file` el plan con responsables y fechas.

## Ejemplo
Empresa mediana de gestión de servicios TIC para terceros: entra por el sector de infraestructura digital; la medida 21.2.d (cadena de suministro) está sin evidencia; acción: cuestionario de seguridad a los cinco proveedores críticos, responsable: compras y seguridad, plazo: 60 días.

## Cuándo no usarla
Para el ENS (cumplimiento ENS), la protección de datos personales (RGPD) o la respuesta técnica a un ataque en curso.

## Formato de salida
Tabla medida | artículo | estado | evidencia | hueco | responsable | fecha, más el procedimiento de notificación con plazos.

## Verificación
La clasificación esencial o importante está motivada, los plazos de 24 horas, 72 horas y un mes figuran y los supuestos y la norma nacional pendiente de verificar están anotados.
