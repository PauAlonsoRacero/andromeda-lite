---
name: informe-de-estado-a-direccion
description: "Elabora el informe de estado de un proyecto o programa para la dirección: semáforo global y por dimensión (alcance, plazo, coste y calidad), avances y hitos, desviaciones con su causa, problemas principales, decisiones que se necesitan y próximos pasos. Úsala cuando pidan un informe de estado, un informe semanal o mensual de proyecto, un semáforo o un resumen para el comité de dirección."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Informe de estado a dirección"
  andromeda-triggers: "informe de estado informe de seguimiento semáforo rag comité de dirección comité de seguimiento estado del proyecto avance de hitos desviaciones decisiones requeridas informe semanal de proyecto informe mensual de proyecto steerco status report project status steering committee informe d'estat del projecte"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "alirezarezvani/claude-skills"
  upstream-path: "project-management/skills/senior-pm"
  upstream-commit: "b0f2dfc1c27038155a910f7bc045d68b6e583a93"
  upstream-license: "MIT"
  upstream-author: "Alireza Rezvani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Una página que permite decidir, no un diario de actividad. Cada dato indica su fuente y fecha de corte; lo estimado se marca como estimado.

1. **Titular**: estado global en una frase, con semáforo (verde: en plan; ámbar: desviación recuperable con acciones; rojo: requiere decisión de la dirección).
2. **Dimensiones**: alcance, plazo, coste, calidad y riesgos, cada una con semáforo y la cifra que lo justifica (por ejemplo, 62 % real frente a 70 % previsto).
3. **Hitos**: hecho en el periodo, próximos con fecha, y desviación en días.
4. **Desviaciones y causas**: qué se desvió, por qué y qué se hace.
5. **Riesgos y problemas**: los tres principales con responsable y acción.
6. **Decisiones requeridas**: qué se pide, a quién, para cuándo y qué pasa si no se decide.
7. **Próximo periodo**: entregas previstas y necesidades de recursos.
8. **Revisión**: una página, sin jerga, cada cifra con fuente y fecha de corte, y el borrador lo valida el director de proyecto antes de enviarlo.

## Ejemplo
«Ámbar: migración del correo con 8 días de retraso por licencias. Coste en plan (21.400 de 28.000 euros). Decisión requerida del director de operaciones antes del 12/05: aprobar la compra de 60 licencias adicionales (3.200 euros) o aceptar la fecha del 15/07.»

## Cuándo no usarla
Para el resumen de una reunión (acta formal) o para construir el plan del proyecto.

## Formato de salida
Informe de una página: titular, tabla de semáforos, hitos, riesgos y decisiones; anexo con el detalle.

## Verificación
Cada semáforo tiene su dato y criterio, las decisiones llevan responsable y fecha límite y las cifras se pueden rastrear a la fuente.
