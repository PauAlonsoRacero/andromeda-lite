---
name: analisis-financiero-basico
description: "Analiza estados financieros básicos de una empresa o unidad: márgenes, liquidez, endeudamiento, rotación, rentabilidad (ROA y ROE), flujo de caja y punto de equilibrio, con la fórmula y la lectura de cada ratio, la comparación con el periodo anterior y los supuestos. Úsala cuando pidan analizar un balance o una cuenta de resultados, calcular ratios financieros o el punto de equilibrio."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Análisis financiero básico"
  andromeda-triggers: "ratios financieros balance cuenta de resultados pérdidas y ganancias margen bruto margen neto liquidez endeudamiento rentabilidad roa roe punto de equilibrio umbral de rentabilidad flujo de caja fondo de maniobra ebitda financial ratios break-even balance sheet income statement anàlisi financera"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "finance/skills/financial-analyst"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Lectura de cuentas para gestores no financieros; no es auditoría ni asesoría fiscal. Los estados se leen en local con `read_file` y se citan las partidas de origen.

1. **Datos**: periodo, criterio contable y si las cifras están auditadas; detecta que el balance cuadra (activo igual a pasivo más patrimonio).
2. **Márgenes**: bruto, de explotación (EBITDA) y neto como porcentaje de ventas.
3. **Liquidez**: ratio corriente (activo corriente entre pasivo corriente), prueba ácida y fondo de maniobra.
4. **Endeudamiento**: deuda entre patrimonio y cobertura de intereses.
5. **Actividad**: periodo medio de cobro y de pago y rotación de existencias.
6. **Rentabilidad**: ROA (resultado entre activo) y ROE (resultado entre patrimonio).
7. **Punto de equilibrio**: costes fijos entre margen de contribución unitario.
8. **Lectura**: tendencia frente al periodo anterior, alertas y qué preguntar a quien aportó los datos.

## Ejemplo
Ventas 1,92 M euros, margen neto 4,1 % (3,2 % el año anterior), ratio corriente 0,9: por debajo de 1, el circulante no cubre las deudas a corto plazo. Alerta: periodo medio de cobro 78 días frente a 52 de pago. Pregunta: qué clientes concentran el cobro pendiente.

## Cuándo no usarla
Para valorar una inversión (caso de negocio), un asiento contable o una previsión futura.

## Formato de salida
Tabla ratio | fórmula | valor | periodo anterior | lectura, y tres conclusiones con sus alertas y supuestos.

## Verificación
Las cifras salen de partidas citadas, cada ratio muestra su fórmula y se indica qué no se puede concluir con los datos disponibles.
