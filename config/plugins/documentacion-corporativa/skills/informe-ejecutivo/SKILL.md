---
name: informe-ejecutivo
description: "Redacta un informe ejecutivo o una nota de decisión para la dirección con la conclusión primero: situación, hallazgos clave, opciones con coste y plazo, recomendación y decisión solicitada, en una o dos páginas con anexos para el detalle. Úsala cuando pidan un informe ejecutivo, una nota de decisión, un briefing para la dirección o convertir un análisis largo en una página para decidir."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Informe ejecutivo y nota de decisión"
  andromeda-triggers: "informe ejecutivo resumen ejecutivo nota de decisión nota para la dirección briefing ejecutivo recomendación opciones coste plazo decisión solicitada una página para decidir executive summary decision memo board paper informe executiu nota de decisió"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
El lector tiene dos minutos y debe poder decidir: la conclusión va al principio y el detalle, al final. Se redacta en local con los datos aportados.

1. **Decisión solicitada** en la primera línea: qué se pide, a quién y para cuándo.
2. **Recomendación** en una frase y su motivo principal.
3. **Situación**: el contexto mínimo para entender el problema, con la cifra clave.
4. **Opciones**: dos o tres, cada una con coste, plazo, riesgo y beneficio; incluye «no hacer nada» como referencia.
5. **Análisis**: los tres hallazgos que sostienen la recomendación, con su fuente; lo estimado se rotula.
6. **Riesgos y supuestos** de la recomendación y cómo se vigilarán.
7. **Próximos pasos** con responsable y fecha si se aprueba.
8. **Anexos**: datos y cálculos para quien quiera comprobarlos.
9. Revisa: frases cortas, sin jerga, números con unidad y comparación.
10. Antes de enviar, comprueba que lo entendería quien no ha seguido el tema y que no incluye datos confidenciales innecesarios.

## Ejemplo
«Se solicita aprobar antes del 30/04 el cambio del proveedor de copias (38.000 euros al año, un 22 % menos). Recomendación: opción B; reduce el RTO de 12 a 4 horas. Riesgo principal: migración de 14 TB; se mitiga con paso paralelo de 30 días.»

## Cuándo no usarla
Para el seguimiento periódico de un proyecto (informe de estado), un acta o un informe técnico detallado.

## Formato de salida
Una a dos páginas: decisión, recomendación, situación, tabla de opciones, riesgos, próximos pasos y anexos.

## Verificación
La decisión y el plazo figuran en la primera línea, cada cifra tiene fuente o está marcada como estimación y se muestran las alternativas.
