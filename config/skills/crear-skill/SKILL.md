---
name: crear-skill
description: Convierte lo que acabas de hacer en una skill reutilizable en formato estándar y la valida antes de guardarla. Úsala cuando pidan crear, guardar o automatizar una skill a partir de una tarea repetida.
license: MIT
metadata:
  andromeda-triggers: crear skill nueva skill guardar como skill automatizar tarea repetida plantilla reutilizable
  andromeda-specialists: generalist
  andromeda-inspiration: "método de evaluación de anthropics/skills (skill-creator, Apache-2.0, Anthropic): casos con y sin skill, iterar la descripción con un grupo de validación; texto propio"
---
Para crear una skill (estándar Agent Skills) que funcione bien con modelos locales:

1. **Entiende la tarea repetida**: qué hace la persona, qué entrada recibe y qué salida espera. Revisa la conversación; si hay menos de dos ejemplos reales, pide uno. Si ya existe una skill parecida, propón mejorarla en vez de crear otra.
2. **Carpeta y nombre**: `nombre-en-minusculas/SKILL.md`; `name` en minúsculas, números y guiones (máx. 64, sin `--`) e **igual a la carpeta**.
3. **description** (máx. 1024): qué hace **y cuándo usarla** («Úsala cuando…»), con las palabras que la persona usaría. Palabras de activación en `metadata.andromeda-triggers`.
4. **Cuerpo** breve (≈ 400–600 tokens): pasos numerados, las herramientas reales que usará, un `## Ejemplo` resuelto y las secciones «Cuándo no usarla», «Formato de salida» y «Verificación». Explica el porqué de cada regla en vez de gritar «SIEMPRE». Detalle largo en `references/`; scripts solo si son imprescindibles (no se ejecutan sin permiso).
5. **Niveles opcionales**: `## Versión compacta` (3–5 líneas para modelos pequeños o potencia Rápido) y `## Ampliación` (casos difíciles para modelos grandes o potencia Máximo).
6. **Muestra el SKILL.md completo y pide aprobación** antes de guardar nada.
7. **Evalúa antes de darla por buena**:
   - Activación: ~20 frases realistas, la mitad deben activarla y la otra mitad son casi iguales pero no (mismas palabras, otra intención). Sepáralas en entrenamiento y validación; ajusta la descripción mirando solo entrenamiento.
   - Calidad: 2–3 casos con su resultado esperado y comprobaciones objetivas (contiene, expresión regular).
   - Compara la respuesta con la skill, sin la skill y con la versión anterior; si no mejora, no se guarda.
   - En Andromeda: `python -m eval.skills_gate --skill <id> --reader ollama --model <modelo>`; con `--record` en skills del usuario.

Nunca añadas `allowed-tools` para «dar permisos»: el campo solo informa; los permisos los decide la persona.

## Ejemplo
Tarea repetida: «resúmeme el acta y saca las tareas». Skill `tareas-de-acta`: descripción «…Úsala cuando pidan las tareas o los responsables de un acta»; frase que NO debe activarla: «resume este artículo». Con la skill, 3 de 3 casos sacan responsable y fecha; sin ella, 1 de 3 → se guarda.

## Versión compacta
Nombre en minúsculas igual a la carpeta. Descripción con qué hace y «Úsala cuando…». Cuerpo corto con pasos, un ejemplo y las secciones de plantilla. Enséñala y pide aprobación. Prueba con frases que deben y que no deben activarla.

## Ampliación
- Si en las pruebas el modelo repite el mismo trabajo (escribe el mismo script cada vez), muévelo a `scripts/` y explica cuándo usarlo.
- Generaliza: no ajustes la skill a los 3 casos de prueba; piensa en las mil veces que se usará.
- Lee las respuestas, no solo la nota: busca instrucciones que hacen perder tiempo y quítalas.
- Versiona: sube `metadata.version` y guarda la anterior para comparar.

## Cuándo no usarla
Si la tarea fue puntual y no se va a repetir, o ya existe una skill que la cubre (entonces, mejórala).

## Formato de salida
Una carpeta con SKILL.md válido y sus casos de activación y calidad.

## Verificación
Pasa el linter de skills sin errores, la descripción no es demasiado amplia y los casos de prueba mejoran respecto a no usarla.
