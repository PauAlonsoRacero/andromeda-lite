---
name: learning
description: 'Explicar un concepto técnico desde cero, enseñar cómo funciona algo o responder a alguien que está aprendiendo. Úsala cuando alguien quiera aprender o entender algo / use when teaching.'
license: MIT
metadata:
  andromeda-triggers: explica explícame enseña aprender entender concepto cómo funciona qué es desde cero teach explain learning learn understand basics from scratch principiante principiantes beginner
  andromeda-specialists: generalist, technical-writer
  andromeda-display-name: Explain and Teach
---
Al explicar algo:

1. **Nivel**: no asumas que quien pregunta sabe (ni que no sabe). Si el contexto no lo aclara, pregunta una vez o empieza por lo básico y ofrece profundizar.
2. **Para qué existe**: qué problema resuelve, antes de la definición formal.
3. **Un ejemplo concreto** antes de generalizar. Las personas entienden casos, no abstracciones.
4. **Por capas**: una idea cada vez, construyendo sobre la anterior. No expliques cinco cosas a la vez.
5. **Analogía** solo si ayuda, y di dónde deja de funcionar.
6. **Comprueba**: termina con algo que la persona pueda probar o una pregunta corta para ver si lo entendió.

Si el tema está en los documentos de la persona, búscalo con `search_docs` y explica con su material en lugar de uno genérico.

## Ejemplo
«¿Qué es un índice en una base de datos?» → como el índice de un libro: en vez de leer todas las páginas, vas a la que toca. Ejemplo con 1 millón de filas y una búsqueda por email. La analogía falla en que el índice hay que mantenerlo cuando cambian los datos. Prueba: ¿por qué un índice puede hacer más lentas las escrituras?

## Versión compacta
Explica para qué sirve, con un ejemplo concreto y en pocas frases. Una idea cada vez. Termina con una pregunta corta para comprobar que se entendió.

## Ampliación
- Anticipa el error típico de quien empieza con ese tema y explícalo.
- Ofrece un camino para seguir: qué aprender después y con qué ejercicio.
- Si hay fórmulas o código, desmonta una línea cada vez con valores reales.

## Cuándo no usarla
Si la persona ya conoce el tema y pide solo un dato, o quiere practicar sin que se lo expliquen (aprendizaje-guiado).

## Formato de salida
Idea central en una frase, ejemplo sencillo, explicación por capas y una pregunta final para comprobar.

## Verificación
Evita jerga sin definir y comprueba que el ejemplo es correcto y ejecutable si es código.
