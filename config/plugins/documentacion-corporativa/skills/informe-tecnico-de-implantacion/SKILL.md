---
name: informe-tecnico-de-implantacion
description: "Redacta el informe técnico de una implantación, migración o proyecto de TI: objetivo y alcance, situación de partida, arquitectura y decisiones, pasos ejecutados con comandos y resultados, pruebas y evidencias, incidencias, resultados frente a los criterios de aceptación, pendientes, conclusiones y anexos. Úsala cuando pidan documentar una implantación, un informe técnico de proyecto o el informe final de una intervención técnica."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file search_files"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Informe técnico de implantación"
  andromeda-triggers: "informe técnico informe de implantación documentar la implantación documentación de cierre informe final técnico evidencias capturas criterios de aceptación arquitectura implantada informe de intervención as-built technical report implementation report informe tècnic d'implantació"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Informe que permite reproducir y auditar el trabajo. Parte de los archivos y salidas reales que se aporten (se leen en local con `read_file`); no inventa resultados.

1. **Control del documento**: título, versión, autor, revisor, fecha y clasificación de confidencialidad.
2. **Objetivo, alcance y criterios de aceptación** acordados con el cliente interno.
3. **Situación de partida**: inventario, versiones y red, con diagrama descrito.
4. **Diseño y decisiones**: arquitectura final, alternativas descartadas y motivo.
5. **Ejecución**: pasos numerados con la orden o configuración, el resultado observado y la fecha.
6. **Pruebas y evidencias**: cada criterio con la prueba, el resultado esperado y el real; capturas o salidas referenciadas.
7. **Incidencias**: qué falló, la causa y cómo se resolvió.
8. **Resultado y riesgos pendientes**: criterios cumplidos o no, deuda técnica y recomendaciones.
9. **Anexos**: configuraciones sin contraseñas ni claves, inventario y glosario.
10. Genera el documento con `write_file` y deja marcados los huecos que falten.

## Ejemplo
Criterio CA-03 «El correo conmuta al nodo secundario en menos de 5 minutos»: prueba: apagar el nodo primario; resultado esperado: servicio en menos de 300 s; real: 212 s (captura 7); estado: cumple.

## Cuándo no usarla
Para un informe para la dirección (informe ejecutivo), un procedimiento reutilizable (SOP) o documentación de código.

## Formato de salida
Documento con las nueve secciones, tabla de criterios de aceptación y anexos sin secretos.

## Verificación
Cada criterio tiene prueba y resultado real, no hay claves ni datos personales y los pasos permiten reproducirlo.
