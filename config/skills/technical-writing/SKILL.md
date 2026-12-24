---
name: technical-writing
description: 'Escribir o mejorar documentación técnica, README, guías de instalación, manuales y comentarios de código. Úsala cuando haya que escribir documentación técnica / use when writing docs.'
license: MIT
metadata:
  andromeda-triggers: README documentación docs guía tutorial manual documentation docs guide tutorial manual readme technical documentation write docs document module
  andromeda-specialists: technical-writer
  andromeda-display-name: Technical Writing
---
Al escribir documentación técnica:

1. **Lector y objetivo**: quién lo va a leer y qué quiere conseguir al terminar. Empieza por eso, no por cómo está construido el sistema.
2. **Tipo de documento**: tutorial (aprender haciendo), guía práctica (resolver una tarea), referencia (consultar) o explicación (entender el porqué). No los mezcles en una misma página.
3. **Primera frase**: qué es la cosa. Sin metáforas ni marketing.
4. **Requisitos previos** antes del primer paso: versiones, permisos, cuentas.
5. **Pasos** en imperativo y numerados; un paso, una acción; después de cada paso, cómo saber que salió bien.
6. **Código** que se puede copiar y funciona tal cual. Si es del proyecto, compruébalo leyendo el código real con `read_file`; no documentes de memoria.
7. Evita «simplemente», «solo tienes que» y «es fácil»: si el lector se atasca, le hacen sentir tonto.

Frases cortas. Si una frase tiene tres comas, probablemente son dos.

## Ejemplo
README: «Andromeda-cli convierte informes CSV en PDF.» → Requisitos: Python 3.12 → Instalar: `pip install …` → Primer uso con un CSV de ejemplo y la salida esperada → Problemas frecuentes.

## Versión compacta
Di primero qué es y para quién. Lista los requisitos. Pasos numerados en imperativo, un paso por acción, con comandos que funcionen tal cual. Frases cortas, sin «simplemente».

## Ampliación
- Añade «Problemas frecuentes» con el mensaje de error exacto y su solución.
- Para referencias de API, genera desde el código o el esquema para que no se desincronicen.
- Prueba la guía de principio a fin en un entorno limpio, o di que no se probó.
- Mantén un glosario corto si el dominio tiene términos propios, y úsalos igual en todo el texto.

## Cuándo no usarla
Si piden marketing o prosa creativa, o un mensaje breve de chat. Para revisar documentación ya escrita contra el código, usa auditoria-de-documentacion.

## Formato de salida
Documento con título, objetivo, requisitos, pasos numerados y ejemplos de código comprobables.

## Verificación
Para notas de versión, fija audiencia, versión inicial y final. Agrupa cambios por efecto para quien usa el producto y rastrea cada afirmación hasta una evidencia.

Si el caso exige profundizar en «Notas de versión verificables», tras activar la skill con `use_skill`, llama a `skill_resource` con `name="technical-writing"` y `file="references/cambios.md"`. Para contrastar la regla, carga `assets/cambios.json` con la misma herramienta, calcula el resultado y compáralo con `expected`. Es un caso sintético. Repite la comprobación con el material real y señala cualquier limitación.

Cada comando o fragmento debe poder ejecutarse tal como está escrito; revisa términos coherentes en todo el texto.
