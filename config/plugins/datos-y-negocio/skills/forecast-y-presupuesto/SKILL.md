---
name: forecast-y-presupuesto
description: "Construye una previsión (forecast) o un presupuesto con tres escenarios (prudente, base y optimista), supuestos explícitos y trazables, estacionalidad, sensibilidad a las variables clave y seguimiento mensual contra lo real. Úsala cuando pidan un forecast, un presupuesto anual, una previsión de ventas o de tesorería o un análisis de sensibilidad."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Previsión y presupuesto"
  andromeda-triggers: "forecast previsión de ventas presupuesto anual previsión de tesorería escenarios prudente base optimista análisis de sensibilidad supuestos estacionalidad rolling forecast previsión rodante pronóstico presupuesto del departamento sales forecast budget scenarios previsió de vendes pressupost anual"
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
Una previsión es un conjunto de supuestos con números, no una adivinanza: cada cifra se apoya en un supuesto escrito. Los datos históricos se leen en local con `read_file`.

1. **Base**: histórico de al menos 12 meses, estacionalidad y hechos extraordinarios que se excluyen (anotados).
2. **Supuestos explícitos**: volumen, precio, mezcla, costes, plantilla, con fuente, responsable y fecha.
3. **Escenarios**: base (lo más probable), prudente (supuestos clave 10 a 20 % peor) y optimista; di qué cambia en cada uno.
4. **Cálculo**: por mes y por línea, con fórmulas visibles en la hoja; la suma cuadra con el total.
5. **Sensibilidad**: qué variable mueve más el resultado y cuánto cuesta un punto de error.
6. **Tesorería**: cobros y pagos con los plazos reales y el saldo mínimo.
7. **Seguimiento**: comparar cada mes lo real con lo previsto, explicar la desviación y reproyectar el resto del año.
8. **Aprobación**: versión, fecha y quién aprueba; los cambios quedan en un registro.

## Ejemplo
Ventas 2025: base 2,05 M euros (+6 % con 3 clientes nuevos, supuesto de comercial), prudente 1,85 M (se pierde el cliente A), optimista 2,2 M. Sensibilidad: 1 punto de precio vale 19.000 euros. Revisión cada día 5 con real frente a previsto.

## Cuándo no usarla
Para analizar cuentas pasadas (análisis financiero) o valorar una inversión puntual.

## Formato de salida
Tabla por mes y escenario, lista de supuestos (supuesto | valor | fuente | responsable) y gráfico de sensibilidad descrito.

## Verificación
Toda cifra remite a un supuesto, los escenarios cuadran con los totales y hay versión aprobada con fecha.
