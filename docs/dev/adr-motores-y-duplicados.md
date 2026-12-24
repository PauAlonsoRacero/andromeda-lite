# ADR — Motores por capas y qué pieza se queda cuando hay dos

Fecha: 24-dic-2026 · Estado: la regla de capas está activa; las tres unificaciones están decididas y sin hacer.

## 1. Regla de capas

`docs/dev/arch-engines.json` reparte `backend/app` entre trece grupos ordenados. Un módulo solo importa de su grupo o de los de abajo:

cimientos, bibliotecas, Continuum (registro), Aegis (permisos y ejecución aislada), Aether (modelos), Atlas (memoria), Hub (herramientas), Foresight (contexto), Pulse (decisión), Iron (bucle), productos, ForgeLab (medir) y superficies.

`python scripts/import_graph.py` la comprueba y `tests/test_layer_dependencies.py` la exige en cada cambio. Falla si aparece una dependencia hacia arriba, un módulo sin grupo o una deuda ya resuelta que sigue apuntada en `pending`.

El reparto es una decisión y no una medida: mover un módulo de grupo se revisa como cualquier cambio de diseño. No vale subir un módulo de grupo solo para que la regla pase.

No queda ninguna dependencia en contra. Los nombres de las herramientas que valida una skill son una lista en `skills/drafts.py`, y una prueba exige que coincida con el registro real.

Cómo se resuelve una dependencia hacia arriba, por orden de preferencia:

1. La pieza compartida no depende de nada: baja a `platform_support` (así bajaron `language.py` y `cancel.py`).
2. El de abajo necesita algo que sabe el de arriba: lo recibe al registrarse. `Tool.shape` y `Tool.prepare` permiten que los artefactos adapten su herramienta sin que el bucle importe el producto.
3. El módulo está en el grupo equivocado: se cambia en el mapa, explicándolo en la revisión.

## 2. Dos bucles de herramientas: se queda `AgentLoop`

| | `harness/query_loop.py` (agente) | `execution/mcp_executor.py` (conectores del chat) |
|---|---|---|
| Compactar cuando no cabe | sí | no |
| Cancelar una herramienta en curso | sí | no |
| Detectar repeticiones | sí | no |
| Reparar argumentos JSON rotos | sí | no |
| Registro de eventos de la ejecución | sí | no |
| Plazo por herramienta desde el bucle | sí | no |
| Aprobación | tarjeta durante la ejecución | queda pendiente y se ejecuta después |

Los conectores del chat pasan a ser herramientas del registro (`mcp__<servidor>__<herramienta>`), como ya lo son las del proyecto en Code. Antes de cambiarlo hay que igualar en `AgentLoop` lo que solo tiene el otro: búsqueda diferida de herramientas del chat, cesión del navegador, bloqueo de escrituras después de leer contenido externo y métricas por conector.

Orden: pruebas que ejecuten los mismos casos por los dos caminos; `AgentLoop` para conectores detrás de un ajuste apagado; comparación con la batería de tareas reales; cambio del valor por defecto; retirada.

## 3. Dos motores de permisos: se queda `PermissionEngine`

`security/permissions.check` conserva su firma y pasa a delegar en el motor. SEC-07 ya igualó las decisiones en los modos comunes. «Preguntar» (agente) y «manual» (chat) siguen siendo modos distintos dentro del mismo motor. La unificación nunca relaja una decisión: si los dos difieren, gana la más estricta, y `docs/dev/matriz-permisos.md` tiene que salir idéntica o más estricta.

Va antes que los bucles: un solo bucle con dos criterios no sirve.

## 4. Tres contratos de modelos: se queda `InferenceBackend`

- `providers/inference_backend.py` `InferenceBackend`: lo usan el agente, el chat y las tareas. Es el contrato que queda.
- `providers/backend_iface.py` `Backend`: aporta el segundo adaptador (`llama-server`, LM Studio), las probabilidades por token y las sondas. Sus dos adaptadores pasan a cumplir `InferenceBackend`.
- `providers/base.py` `ModelProvider`: queda para listar, descargar y cargar modelos. Hoy también da el `chat` con el que el agente habla con servidores locales compatibles con OpenAI (`providers/compat_chat.py`); esa vía pasa a ser un adaptador de `InferenceBackend`.

Es el paso previo a gestionar llama.cpp como segundo motor: ahora hay dos clientes distintos para el mismo tipo de servidor.

## 5. Orden

1. Permisos. 2. Contrato de modelos. 3. Bucles. Uno por rama, con `main` en verde y sin otros cambios abiertos sobre `harness/query_loop.py`.
