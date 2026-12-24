---
name: revision-adversarial
description: "Somete una decisión, un plan o un cambio importante a una revisión adversarial antes de darlo por bueno: escribir qué se afirma, aislar la parte más pequeña revisable, atacarla con ojos frescos buscando fallos y supuestos, incorporar lo encontrado y parar en un número fijo de rondas. Úsala cuando haya mucho en juego, el código sea desconocido o pidan cuestionar cada supuesto antes de seguir."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_file search_files find_symbol run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Revisión adversarial"
  andromeda-triggers: "revisión adversarial cuestiona cada supuesto busca fallos ocultos ponlo en duda segunda opinión mucho en juego producción migración irreversible abogado del diablo del cambio doubt driven adversarial review challenge assumptions revisió adversarial segunda opinión intenta romper la solución"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "addyosmani/agent-skills"
  upstream-path: "skills/doubt-driven-development"
  upstream-commit: "57d90c8b288b6d87787e6451f24af6e095ef4488"
  upstream-license: "MIT"
  upstream-author: "Addy Osmani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Una afirmación no se da por buena hasta que ha sobrevivido a alguien que intenta romperla.

1. **Afirmación**: escribe en una o dos frases qué se da por cierto («esta migración no pierde datos», «este cambio no rompe la API»).
2. **Unidad mínima**: aísla lo más pequeño que hay que revisar (una función, un paso del plan, un diff), con su contrato: qué entra, qué sale y qué debe cumplirse.
3. **Duda con ojos frescos**: revisa SOLO esa unidad y el contrato, olvidando tu razonamiento previo, buscando:
   - entradas que lo rompen (vacío, enorme, concurrente, repetido);
   - supuestos no comprobados sobre el entorno o los datos;
   - lo que pasa si falla a mitad;
   - pruebas que pasarían aunque estuviera mal.
   Comprueba en el código con `read_file`, `search_files` y `find_symbol`; si puedes demostrar un fallo con un test, hazlo con `run_command` (con permiso).
4. **Reconcilia**: cada hallazgo se corrige, se descarta con motivo o queda como riesgo aceptado por la persona.
5. **Para**: como máximo tres rondas. Si cada ronda encuentra algo grave, el problema es de diseño: dilo en vez de seguir parcheando.

Para tareas triviales no merece la pena: úsala donde un error cueste caro.

## Ejemplo
Afirmación: «renombrar la columna email es seguro». Unidad: la migración. Duda: ¿qué lee la versión antigua mientras se despliega la nueva? → se rompe durante el despliegue. Reconciliación: expandir y contraer (añadir columna, copiar, migrar lectores, borrar después).

## Versión compacta
Escribe qué das por cierto. Revisa solo esa parte buscando cómo romperla: entradas raras, supuestos sin comprobar, fallos a mitad. Corrige, descarta o acepta cada hallazgo. Máximo tres rondas.

## Ampliación
- Si tienes otro modelo disponible, úsalo como revisor con solo la unidad y el contrato; un revisor que ve tu razonamiento tiende a darte la razón.
- Separa hechos comprobados de sospechas en la respuesta.
- Guarda en el plan los riesgos aceptados y quién los aceptó.

## Cuándo no usarla
Para revisar un diff ajeno de forma normal (code-review) o comprobar que algo está terminado (verificar-antes-de-terminar).

## Formato de salida
Afirmación, unidad revisada, hallazgos por ronda con su resolución y riesgos aceptados.

## Verificación
Cada hallazgo tiene evidencia o queda marcado como sospecha, y no hubo más de tres rondas.
