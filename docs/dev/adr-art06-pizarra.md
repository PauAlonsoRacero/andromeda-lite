# ADR · ART-06: pizarra con lienzo propio (17-nov-2026)

Estado: **decidido**.

## Contexto
La pizarra necesita notas, formas, conectores y exportación. Opciones: Excalidraw/tldraw (React, pesados, licencias y telemetría a revisar) o un lienzo SVG propio.

## Decisión
Lienzo **SVG propio** en SolidJS (`ArtifactStudio.jsx`): nodos arrastrables con `pointer events`, aristas como líneas. El modelo es declarativo (`nodes`, `edges`, `groups`) y lo manipulan igual el usuario y el agente (`flow` y `connect`).

## Motivos
- Sin dependencias nuevas, sin telemetría ni red: todo local.
- Exportar SVG y PNG se hace desde el modelo (SVG con texto escapado; PNG con PIL y se reabre para verificar), no desde el DOM.
- 400 nodos se generan y se exportan a SVG y PNG en menos de 8 s (umbral de la prueba de rendimiento en `tests/test_v10_art_artefactos.py`; en este equipo tarda bastante menos).

## Límites
2000 nodos y 4000 aristas. Sin colaboración simultánea, sin dibujo a mano alzada, sin imágenes dentro de la pizarra.
