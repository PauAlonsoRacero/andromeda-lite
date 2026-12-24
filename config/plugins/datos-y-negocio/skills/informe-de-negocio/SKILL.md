---
name: informe-de-negocio
description: "Prepara el informe periódico de negocio (mensual o trimestral) con un resumen para la dirección, KPI frente a objetivo y al periodo anterior, variaciones explicadas por causa, oportunidades y amenazas, y acciones con responsable. Úsala cuando pidan un informe mensual o trimestral de resultados, un informe de gestión o un análisis de negocio con KPI."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Informe de negocio periódico"
  andromeda-triggers: "informe mensual de negocio informe de gestión resultados del mes resultados del trimestre comparativa con el periodo anterior business review qbr informe trimestral de resultados reporting de gestión informe de negocio con kpis desviación frente al objetivo informe de gestió"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Informe breve y comparable mes a mes. Cifras solo de los datos aportados (se leen en local con `read_file`); cualquier estimación se rotula como tal.

1. **Titular**: una frase con el resultado global y el principal mensaje.
2. **KPI**: tabla con valor real, objetivo, periodo anterior, variación y semáforo.
3. **Variaciones**: las dos o tres mayores, con su causa verificada (volumen, precio, mezcla, coste) y la fuente; si la causa no se conoce, se dice.
4. **Contexto**: hechos del periodo que explican los números (campañas, incidencias, estacionalidad).
5. **Riesgos y oportunidades** para el próximo periodo, con impacto estimado.
6. **Acciones**: qué se hará, quién y cuándo, y el efecto esperado en el KPI.
7. **Anexo**: definiciones, fuentes y cambios metodológicos respecto al informe anterior.
8. **Revisión**: el propietario de cada KPI confirma las cifras antes de enviar y se archiva la versión enviada con su fecha.

## Ejemplo
«Ventas del trimestre 1,92 M euros, 4 % por debajo del objetivo y 6 % por encima del año anterior. La desviación se explica por menor volumen en la línea B (-9 %, retraso de un cliente grande, fuente: CRM). Acción: cerrar el pedido pendiente antes del 20/04, responsable: director comercial.»

## Cuándo no usarla
Para el resumen de un proyecto concreto (informe de estado), la definición de indicadores o un informe técnico.

## Formato de salida
Documento de una a dos páginas con titular, tabla de KPI, variaciones, riesgos y tabla de acciones.

## Verificación
Cada variación tiene causa y fuente, cada acción tiene responsable y fecha y los cambios de definición figuran en el anexo.
