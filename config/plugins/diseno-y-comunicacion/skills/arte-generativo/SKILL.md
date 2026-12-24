---
name: arte-generativo
description: "Crea arte generativo original como página interactiva de Andromeda: primero una filosofía algorítmica en prosa, después un canvas con aleatoriedad con semilla, parámetros ajustables y botones para explorar variaciones, todo sin librerías externas. Úsala cuando pidan arte generativo, arte algorítmico, campos de flujo, sistemas de partículas o arte con código."
license: MIT
compatibility: "Andromeda Lite 1.2+. Pensada para un modelo local pequeño o mediano. Sin red."
allowed-tools: "artifact_templates artifact_create artifact_read artifact_patch artifact_check skill_resource"
metadata:
  version: "1.0.0"
  andromeda-display-name: "Arte generativo"
  andromeda-triggers: "arte generativo arte algorítmico arte con código generative art algorithmic art creative coding campo de flujo flow field partículas particle system patrones generativos ruido perlin semilla aleatoria art generatiu"
  andromeda-modes: "code, chat"
  andromeda-network: "none"
  andromeda-invocation: "both"
  andromeda-authorship: "propia: texto escrito para Andromeda (licencia del proyecto)"
  andromeda-inspiration: "anthropics/skills, skills/algorithmic-art (Apache-2.0, Anthropic): filosofía algorítmica primero, después código con semilla y parámetros; texto propio"
---
Objetivo: una pieza original que se pueda explorar (semilla y parámetros), no una imagen fija ni una copia de un artista.

1. **Filosofía primero**: escribe 3–5 párrafos que nombren un movimiento estético propio (por ejemplo «Erosión orgánica») y describan qué proceso computacional lo expresa: qué fuerzas, qué ritmo, qué emerge. Evita repetir trabajos reconocibles de artistas vivos; inspírate en procesos de la naturaleza o del oficio.
2. **Traduce a parámetros**: lista 4–8 parámetros con nombre, rango y efecto (densidad, escala del ruido, velocidad, paleta, grosor). Lo que no se pueda ajustar, no se explora.
3. **Construye la página** con `artifact_create` siguiendo `references/plantilla-canvas.md`: un canvas, controles a la izquierda, semilla visible, botones «anterior / siguiente / aleatoria» y «descargar» (puente `Andromeda.download`).
4. **Aleatoriedad con semilla**: todo número aleatorio sale del generador con semilla de la plantilla; la misma semilla da la misma pieza. Ruido coherente: usa la implementación de ruido de la plantilla, no una librería.
5. **Respeta el entorno**: sin scripts ni fuentes externos, sin `innerHTML`, sin almacenamiento; dibuja con la API de canvas. Repasa con `artifact_check`.
6. **Técnicas**: elige de `references/tecnicas.md` la que exprese la filosofía; combina como mucho dos.
7. **Itera**: enseña 3 semillas distintas y pregunta qué dirección le gusta; ajusta rangos, no reescribas la pieza.

## Ejemplo
Filosofía «Sedimento»: capas que se depositan lentamente y se curvan bajo una presión invisible. Parámetros: capas (20–200), presión (0–1), escala del ruido (0,001–0,02), paleta (arena, arcilla, pizarra). Técnica: líneas desplazadas por ruido + acumulación con transparencia. Semilla 4172 muestra estratos suaves; 9031, plegados.

## Versión compacta
Escribe un párrafo con la idea de la pieza. Elige 4 parámetros con su rango. Usa la plantilla de `references/plantilla-canvas.md`: canvas, semilla y botones. Todo lo aleatorio sale de la semilla. Nada externo.

## Ampliación
- Modo animado y modo estático (render completo para descargar) con el mismo algoritmo.
- Paletas derivadas del tema de la filosofía, 3–5 colores, con un color de fondo que no sea blanco puro.
- Rendimiento: limita partículas por fotograma y usa requestAnimationFrame; muestra los fps si hay más de 5.000 elementos.
- Descarga de la imagen como PNG en data: con el nombre «pieza-semilla-N».

## Cuándo no usarla
Para gráficos de datos (visualizacion-de-datos), ilustraciones con un modelo de imagen (generate_image) o diseño de una página (direccion-visual).

## Formato de salida
Filosofía en prosa, tabla de parámetros y la página interactiva con la semilla inicial.

## Verificación
La misma semilla reproduce la misma pieza, no hay recursos externos y `artifact_check` pasa.
