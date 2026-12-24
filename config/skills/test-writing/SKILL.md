---
name: test-writing
description: 'Escribir o mejorar tests automáticos (unitarios, de integración, de regresión) y decidir qué casos cubrir antes de dar un cambio por bueno. Úsala cuando pidan escribir o mejorar tests / use when writing tests.'
license: MIT
metadata:
  andromeda-triggers: tests test unitario pytest jest vitest cobertura casos límite regresión mock fixture escribe tests añade tests testing unit test coverage regression
  andromeda-specialists: software-engineering, verifier
  andromeda-display-name: Test Writing
---
Al escribir tests, sigue este orden:

1. **Qué debe cumplirse**: formula en una frase cada comportamiento a probar. Si no puedes, falta entender el código; léelo antes con `read_file`.
2. **Marco del proyecto**: busca tests existentes (`find_files` con `test_*` o `*.test.*`) y copia su estilo, fixtures y forma de ejecutarlos. No introduzcas otro marco.
3. **Casos**: el normal, los límites (vacío, uno, máximo, justo por encima), las entradas inválidas y el error esperado. Si es un bug, primero un test que **falla** por la causa real y después la corrección.
4. **Estilo**: un comportamiento por test, nombre que diga qué y cuándo, datos mínimos, sin depender del orden, la hora ni la red.
5. **Dobles**: simula solo lo que cruza una frontera (red, disco, reloj). Un test que simula todo prueba el simulador.
6. **Comprueba que puede fallar**: rompe a propósito el código (o invierte una condición) y confirma que el test se pone rojo.

Si puedes ejecutarlos (`run_command`, con permiso), hazlo y da el resultado real. Si no puedes, dilo: no afirmes que pasan.

## Ejemplo
`es_par(n)`: test_es_par_con_cero, test_es_par_con_negativo_impar (`-3` → False), test_es_par_rechaza_texto (`"4"` → TypeError). Al invertir `%` por `//` el segundo test se pone rojo: protege.

## Versión compacta
Usa el marco de tests que ya tenga el proyecto. Escribe un test por comportamiento: caso normal, un límite y un error. Nombres que digan qué prueban. Si puedes ejecutarlos, da el resultado real; si no, dilo.

## Ampliación
- Tests de propiedades (hypothesis, fast-check) cuando la función tiene una regla general («ordenar dos veces = ordenar una»).
- Integración: una prueba por frontera real (base de datos en memoria, servidor de pruebas) además de las unitarias.
- Tests inestables: busca hora, aleatoriedad sin semilla, orden de diccionarios o esperas fijas; arregla la causa, no reintentes.
- Mide la cobertura solo para encontrar ramas sin probar, no como objetivo.

## Cuándo no usarla
Si piden arreglar el código o escribir la función en vez de sus pruebas.

## Formato de salida
Pruebas con nombres que describen el comportamiento: caso normal, límites y errores; y cómo ejecutarlas.

## Verificación
Extrae una regla observable por escenario. Define valores a ambos lados de cada límite, la igualdad exacta y un caso inválido. Controla las dependencias externas.

Si el caso exige profundizar en «Pruebas de límites y caducidad», tras activar la skill con `use_skill`, llama a `skill_resource` con `name="test-writing"` y `file="references/fronteras.md"`. Para contrastar la regla, carga `assets/fronteras.json` con la misma herramienta, calcula el resultado y compáralo con `expected`. Es un caso sintético. Repite la comprobación con el material real y señala cualquier limitación.

Comprueba que cada prueba puede fallar por la razón que declara y que no depende de orden, hora ni red.
