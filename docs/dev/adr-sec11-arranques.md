# ADR · SEC-11 y N-06: arranques automáticos, descargas y diagnóstico (12-nov-2026)

Estado: **decidido** (lo decidió el chat de implementación el 12/11, por encargo del dueño, que pidió «toma la decisión»). Se puede revertir cambiando los valores por defecto en `backend/app/core/flags.py`, `frontend/src/stores/settings.js` y `backend/app/observability/diagnostics.py`.

## Problema (G-042 / G-043)
- El código del servidor y el CHANGELOG decían «Andromeda nunca arranca Ollama», pero `desktop.py:wake_ollama` lanzaba `ollama serve` siempre.
- SECURITY.md prometía que la descarga de modelos usa la red «solo cuando las lanzas o las activas», pero `ensure_semantic_memory` descargaba el modelo de embeddings al arrancar sin preguntar. Tampoco miraba el modo «Sin red»: solo comprobaba `andromeda_network_egress`.

## Opciones de arranque de Ollama
- **A.** No arrancarlo nunca, como dice el texto.
- **B.** Arrancarlo siempre y corregir el texto.
- **C.** Que sea un ajuste visible, activado de serie.

**Elegida: C.** `ollama serve` es un proceso local que no sale a la red, y obligar a abrirlo a mano estropea la primera experiencia, que es el objetivo de Lite. Por eso queda activado de serie y se puede apagar en Ajustes → Capacidades («Arrancar Ollama al abrir Andromeda», `andromeda_ollama_autostart`). El servidor de Andromeda sigue sin arrancarlo nunca. Lo hace solo la app de escritorio, y solo si el ajuste está activo (`desktop.ollama_autostart_allowed()`).

## Descarga del modelo de embeddings
**Elegido: consentimiento explícito.** El flag `andromeda_embed_auto_download` viene apagado de serie.
- Sin consentimiento, el estado pasa a `needs_consent` y la memoria funciona por palabras clave.
- El panel de Memoria muestra «Descargar modelo», que llama a `POST /api/memory/semantic/download {"confirm": true}`.
- Con «Sin red» o con la red apagada no se descarga nada, ni con consentimiento: el endpoint responde 409.
- Cada descarga queda anotada en el panel de conexiones (`netpolicy.guard`).

Motivo: es la única forma de que la promesa pública de SECURITY.md sea cierta sin dejar de prometer algo.

## N-06: diagnóstico activado de serie
**Elegido: metadatos activados de serie; contenido apagado y con caducidad.**
- El registro de metadatos (tiempos, longitudes, rutas, sin contenido) sigue activado: sin él no se puede reconstruir un fallo, y ya pasa por la redacción de SEC-09.
- El registro con contenido solo se activa a mano, caduca a los 60 minutos (`ANDROMEDA_DIAG_CONTENT_TTL_MIN`) y el panel muestra en naranja «Guardando contenido hasta las HH:MM».
- Activarlo por variable de entorno (desarrollo) no caduca.
- Los `diagnostics*.jsonl` de más de 14 días se borran al arrancar.

## Pruebas
- `tests/test_v10_sec11_salidas_y_arranques.py`: arranque completo con un guardián de sockets (0 conexiones externas); sin consentimiento no se descarga nada y no se registra ninguna salida; con consentimiento sí, y queda anotado; «Sin red» lo impide; `wake_ollama` respeta el ajuste; la promesa pública coincide con el comportamiento.
- `tests/test_v10_sec09_canario_diagnostico.py`: caducidad del contenido, valores por defecto, retención y `content_until` en el estado.

## No probado
El arranque real de `ollama serve` en macOS y Windows. El guardián de sockets corre en modo prueba (`ANDROMEDA_ENVIRONMENT=test`), en el que algunas tareas de fondo se desactivan; la lógica de descarga se prueba aparte, llamándola directamente.
