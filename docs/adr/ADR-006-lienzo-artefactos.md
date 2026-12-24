# ADR-006: Librería de lienzo para los entornos Design y Pizarra (UX-011 F3)

## Estado
Propuesta — pendiente de decidir. No bloquea F1 (Docs, Slides, Hoja) ni F2 (Data), que ya usan el registro de tipos de UX-011.

## Contexto

UX-011 pide que cada tipo de artefacto tenga su propio entorno. Design (tableros, formas, texto, zoom) y Pizarra
(lienzo infinito, rejilla, notas, flechas, «mapear un sistema») necesitan un lienzo de verdad. Hoy hay:

- **Design**: HTML/SVG dentro de un `iframe sandbox="allow-scripts"` sin same-origin; la selección llega por `postMessage`
  validado (`services/artifactfw.js::validarMensaje`) y cada cambio es un parche revalidado en el servidor.
- **Pizarra**: un `<svg>` propio de ~30 líneas (`artifacts/whiteboard/WhiteboardEnv.jsx`) con nodos arrastrables y aristas.

Restricciones de Andromeda Lite que pesan en la decisión:

1. **Local y sin red**: nada se carga de un CDN; cualquier librería va empaquetada en el build y pasa la CSP actual
   (`script-src 'self'`, sin `unsafe-eval` en Windows; ver DBG-012).
2. **Sin dependencias con clave de producción** (lo pide el maestro): una librería que muestre marca de agua o exija
   licencia comercial para distribuirse queda fuera.
3. **SolidJS** (ADR-002): una librería que necesite React obliga a meter un segundo runtime y un puente.
4. **El contenido del lienzo no es de confianza** (puede escribirlo el modelo): el modelo de datos vive en el servidor
   (`backend/app/artifacts/kinds/{design,board}.py`), que valida y versiona; el lienzo solo pinta y emite parches.

## Opciones

| Opción | Licencia | Encaje | Riesgo |
|---|---|---|---|
| **0. No adoptar** (seguir con SVG propio + iframe aislado) | propia | total; sin dependencias | hay que escribir zoom/pan, selección múltiple, flechas con anclaje y auto-layout a mano |
| 1. tldraw | licencia propia del SDK; uso en producción con clave/marca de agua | React | **descartada** por la restricción 2 |
| 2. Excalidraw | MIT | React | segundo runtime (~1 MB), puente Solid↔React, modelo propio difícil de mapear a parches |
| 3. Konva | MIT | agnóstica (canvas 2D) | dibujo en canvas: accesibilidad y texto seleccionable hay que añadirlos; tamaño moderado |
| 4. Fabric.js | MIT | agnóstica (canvas 2D) | API orientada a objetos mutables; serialización propia que habría que traducir a parches |

Licencias anotadas según la documentación pública de cada proyecto; **comprobarlas de nuevo en la versión exacta antes
de adoptar nada** (las licencias de SDK cambian).

## Decisión (propuesta)

**Opción 0 para la Pizarra y para Design en 1.2**: seguir con el SVG propio y el iframe aislado, ampliados por fases
(zoom/pan y rejilla → flechas ancladas → `layout_auto` en el servidor). Motivos: cero dependencias nuevas, la CSP no
cambia, el modelo de datos ya es el del servidor y el riesgo de seguridad no crece.

Reabrir el ADR y evaluar **Konva** (opción 3) si se cumple cualquiera de estas condiciones:
- una pizarra real de usuario supera ~300 nodos y el SVG baja de 30 fps en el M4 Max (medirlo, no suponerlo), o
- Design necesita edición de trazados (lápiz/curvas) que no compense escribir.

## Confianza local y remota

- **Local** (lo único que hay en Lite): el lienzo corre en el WebView con la CSP de la app; el contenido de diseño, en un
  iframe sin same-origin. Una librería nueva hereda esas barreras: no puede usar `eval` ni red.
- **Remoto** (fuera de alcance; SRV/RET del maestro): si algún día el lienzo se sirve a otro equipo, el servidor sigue
  siendo la única fuente de verdad (parches con revisión base); no se aceptaría el estado serializado del cliente.

## Consecuencias

- F3 no queda bloqueada: Design y Pizarra ya tienen su módulo y layout propios en `artifacts/<tipo>/` y se pueden
  ampliar sin tocar otros tipos.
- Si se adopta una librería: entra solo en el módulo de su tipo (regla «ningún tipo importa componentes de otro»,
  comprobada en `tests/test_ux011_entornos.py`), vendorizada y con su licencia anotada en `THIRD_PARTY_LICENSES.md` y `docs/LICENCIAS-DEPENDENCIAS.md`.
- Rollback trivial: el registro (`artifacts/registry.js`) apunta cada tipo a su módulo; volver al SVG propio es cambiar
  una línea.
