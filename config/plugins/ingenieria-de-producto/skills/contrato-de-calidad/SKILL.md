---
name: contrato-de-calidad
description: "Fija por escrito el listón de calidad de un proyecto (suelo que siempre se cumple, umbrales con su comando de comprobación, trinquetes que no dejan empeorar) a partir de lo que ya existe y de cuatro preguntas con valor por defecto, y vigila que los cambios no lo rebajen en silencio (tests saltados, supresiones nuevas, aserciones quitadas). Úsala cuando pidan definir estándares de calidad, puertas de calidad o evitar que el agente rebaje el listón."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "find_files read_file search_files run_command write_file edit_file skill_resource"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Contrato de calidad"
  andromeda-triggers: "listón de calidad estándares de calidad define los estándares puertas de calidad quality gates umbral de cobertura no rebajar la calidad trinquete ratchet que el agente no haga trampas tests saltados supresiones noqa contrato de calidad constraints.md criteris de qualitat"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "addyosmani/agent-skills"
  upstream-path: "skills/constraint-driven-development"
  upstream-commit: "57d90c8b288b6d87787e6451f24af6e095ef4488"
  upstream-license: "MIT"
  upstream-author: "Addy Osmani"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Por qué: un agente escribe más en una tarde de lo que alguien lee en una semana. El juicio pasa de la cabeza a comprobaciones escritas, con números elegidos y un comando que da el veredicto. Si no hay comando, es un deseo, no una regla.

1. **Detecta antes de preguntar** con `find_files` y `read_file`: lenguaje, ejecutor de tests, linters, cobertura actual (ejecuta la suite una vez con `run_command` si hace falta), CI e instrucciones del proyecto (ANDROMEDA.md, AGENTS.md). Resume en dos líneas lo encontrado.
2. **Cuatro preguntas, cada una con valor por defecto** (`references/preguntas-y-umbrales.md`): qué dimensiones además del suelo, bloquear o avisar, números propios o medir y mantener, y cuánto puede tardar la comprobación. «No sé» es una respuesta válida: se aplica el valor por defecto. No más de cuatro.
3. **Escribe el contrato** en un archivo en la raíz (por ejemplo CALIDAD.md) y enlázalo desde las instrucciones del proyecto: suelo, tabla «dimensión · regla · comando · cuándo», lo medido aún no exigido y fecha de revisión.
4. **Suelo** (siempre, sin configurar): sin supresiones nuevas de linters o tipos, sin funciones a medio hacer ni excepciones tragadas, sin tests saltados o borrados sin motivo, sin secretos en el código, y el contrato no se rebaja para que algo pase.
5. **Trinquete** cuando no hay número: mide hoy y no dejes empeorar (tolerancia 0,5 %).
6. **Vigila el listón** en cada cambio: busca en el diff las señales de `references/senales-de-rebaja.md` con `search_files`. Si aparece una, para y pregunta; no la aceptes en silencio.
7. **Sin persona delante** (ejecuciones automáticas): aplica solo el suelo, dilo y deja lo demás marcado para una persona.

## Ejemplo
Proyecto Python con pytest y ruff, sin cobertura medida. Respuestas: cobertura y seguridad; bloquear el suelo y avisar lo demás; medir y mantener; 90 s. Contrato: ruff sin errores (`ruff check`, cada edición), cobertura de líneas cambiadas ≥ la de hoy (74 %, trinquete), bandit sin medium ni high (al final de la tarea).

## Versión compacta
Mira qué herramientas de calidad tiene el proyecto. Haz como mucho cuatro preguntas con su respuesta por defecto. Escribe las reglas con el comando que las comprueba. En cada cambio, busca tests saltados, supresiones nuevas o aserciones quitadas y pregunta antes de aceptarlas.

## Ampliación
- Separa «cada edición» (rápido: lint, tipos), «fin de tarea» (tests, cobertura) e «integración continua» (seguridad, rendimiento).
- Toda rebaja del contrato va con motivo y fecha en el propio archivo y en el registro de cambios.
- Revisa el contrato cada trimestre: una regla que nadie hace cumplir se quita o se automatiza.

## Cuándo no usarla
Si el proyecto ya tiene contrato y no se cambia (léelo y síguelo), en scripts de usar y tirar, para revisar un cambio concreto (code-review) o para montar la integración continua (pipeline-ci).

## Formato de salida
Resumen de lo detectado, respuestas a las cuatro preguntas, el archivo del contrato y, en cada cambio, las señales de rebaja encontradas.

## Verificación
Cada regla tiene número y comando, el suelo está completo y ningún cambio rebaja el listón sin motivo escrito.
