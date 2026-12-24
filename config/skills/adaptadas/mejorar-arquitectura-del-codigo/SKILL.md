---
name: mejorar-arquitectura-del-codigo
description: "Busca en un proyecto dónde la arquitectura frena los cambios y propone hacer los módulos más profundos: interfaz pequeña que esconde mucho, cambios que tocan un solo sitio y tests a través de la interfaz. Úsala cuando pidan mejorar la arquitectura de un código, encontrar módulos mal partidos o decidir qué reestructurar primero."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "list_dir find_files search_files find_symbol read_symbol read_file run_command"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Mejorar la arquitectura del código"
  andromeda-triggers: "mejorar la arquitectura del código arquitectura del proyecto módulos profundos módulos superficiales acoplamiento qué reestructurar primero deuda de arquitectura deep modules codebase architecture improve architecture millorar l'arquitectura"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  upstream-repo: "mattpocock/skills"
  upstream-path: "skills/engineering/improve-codebase-architecture"
  upstream-commit: "4cf254eb8ad1036500595515332f8b3030c25cce"
  upstream-license: "MIT"
  upstream-author: "Matt Pocock"
  upstream-adaptation: "reescrita para Andromeda (no es copia literal)"
---
Vocabulario: **módulo profundo** = interfaz pequeña que esconde mucha lógica; **superficial** = interfaz casi tan compleja como lo que hace. Lo profundo se entiende, se prueba y se cambia en un solo sitio.

1. **Dónde mirar**: si la persona señala una zona, empieza por ella. Si no, mira qué archivos cambian más (`git log` con `run_command`, con permiso): ahí la mejora rinde.
2. **Lee primero** el glosario del dominio y las decisiones de arquitectura si existen; no reabras una decisión documentada sin un motivo fuerte.
3. **Explora** con `list_dir`, `find_files`, `find_symbol` y `read_symbol`, apuntando la fricción:
   - entender un concepto obliga a saltar entre muchos módulos pequeños;
   - funciones extraídas solo para poder probarlas, mientras los fallos están en cómo se llaman;
   - módulos que se filtran entre sí;
   - zonas sin tests o imposibles de probar por su interfaz.
4. **Prueba del borrado**: si borras el módulo sospechoso, ¿la complejidad se concentra en un sitio o solo se mueve? Si se concentra, es candidato.
5. **Candidatos**: para cada uno, archivos, problema, propuesta en palabras llanas, beneficio (qué cambios serán locales, qué tests mejoran) y fuerza de la recomendación (fuerte, a explorar, especulativa).
6. **Recomienda uno** para empezar y pregunta cuál explorar. No diseñes interfaces todavía.

## Ejemplo
Pedidos: validar, calcular precio y aplicar descuentos viven en 7 archivos de 20 líneas que siempre cambian juntos → módulo «Cálculo de pedido» con una función pública `calcular(pedido)`; los tests pasan a probar casos de negocio y no funciones sueltas. Fuerte.

## Versión compacta
Mira qué partes cambian más. Busca módulos con interfaz casi tan grande como su contenido y conceptos repartidos en muchos archivos. Propón dos o tres candidatos con archivos, problema, propuesta y beneficio. Recomienda uno y pregunta.

## Ampliación
- Una abstracción con un solo uso es una costura hipotética; con dos, real. No crees adaptadores para casos que no existen.
- Para el candidato elegido, recorre las decisiones con preguntas (interrogar-un-plan) antes de diseñar.
- Si se rechaza con un motivo de peso, propón dejarlo escrito como decisión para no volver a sugerirlo.

## Cuándo no usarla
Para cambios pequeños sin cambiar estructura (refactoring, simplificar-codigo) o para documentar una decisión ya tomada (arquitectura).

## Formato de salida
Lista de candidatos con archivos, problema, propuesta, beneficio y fuerza, y la recomendación para empezar.

## Verificación
Cada candidato cita archivos reales leídos y pasa la prueba del borrado; no se propone ninguna interfaz sin que la persona elija.
