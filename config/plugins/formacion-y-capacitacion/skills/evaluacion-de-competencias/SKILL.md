---
name: evaluacion-de-competencias
description: "Evalúa competencias técnicas de empleados o candidatos con una prueba práctica: una pregunta cada vez (test, respuesta corta o caso práctico), corrección con explicación, nivel por área frente al perfil del puesto y plan de desarrollo, con confidencialidad de los resultados individuales. Úsala cuando pidan evaluar el nivel de una persona o un equipo, preparar una prueba técnica de selección o un diagnóstico de competencias."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "read_document search_docs write_file"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Evaluación de competencias técnicas"
  andromeda-triggers: "evaluación de competencias prueba técnica diagnóstico de competencias nivel del equipo matriz de competencias evaluar candidato entrevista técnica prueba de nivel perfil del puesto brecha de competencias plan de desarrollo skills assessment technical assessment competency matrix avaluació de competències"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: escrita desde cero para Andromeda (licencia del proyecto)"
---
Evaluación justa y comparable: mismas preguntas y criterios para todos y resultados solo para quien corresponde (la persona y su responsable). Banco de preguntas en local.

1. **Perfil**: puesto, áreas de competencia y nivel esperado de cada una (básico, intermedio o avanzado), tomados del perfil o de la matriz de competencias.
2. **Banco**: preguntas por área y nivel con respuesta correcta, criterio de puntuación y explicación; si hay documentación interna, se apoya en ella con `search_docs`.
3. **Sesión**: una pregunta cada vez, numerada (por ejemplo 3/10), sin dar la solución antes de que respondan.
4. **Corrección**: di si es correcta, por qué y, en un test, por qué falla la opción más tentadora; los casos prácticos se puntúan con una rúbrica.
5. **Resultado**: puntuación por área y brecha frente al nivel esperado; sin comparar con otras personas.
6. **Plan de desarrollo**: dos o tres acciones (formación, mentoría, práctica) con plazo.
7. **Registro**: guarda con `write_file` el informe con fecha, versión del banco y evaluador; los datos personales se limitan a lo necesario.

## Ejemplo
Pregunta 2/8, redes: «¿Qué puerto usa SSH por defecto?» Respuesta «23»: incorrecta, es el 22; el 23 es Telnet, sin cifrado. Área Redes: 5/8 frente a nivel intermedio esperado; acción: laboratorio guiado de segmentación en 30 días.

## Cuándo no usarla
Para decisiones de contratación o despido sin intervención humana, ni para memorizar con tarjetas (flashcards).

## Formato de salida
Una pregunta por turno; al final, tabla área | puntuación | nivel esperado | brecha y plan de desarrollo.

## Verificación
Las preguntas son las mismas para todos, cada corrección explica el porqué y el informe solo lo recibe quien corresponde.
