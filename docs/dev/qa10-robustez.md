# QA-10 · Robustez, migración y recuperación
Todo en carpetas temporales (`tests/test_v10_qa10_robustez.py`, 13 pruebas). Nunca se tocan datos reales.

| Escenario | Resultado esperado | Prueba |
|---|---|---|
| R1 Ollama cae y vuelve | el estado pasa a `absent/error` con causa y acción; el chat falla con error controlado y el backend sigue vivo; al volver, el chat responde en ≤ `_FAILURE_CACHE_S` (5 s) + margen | `test_r1_*` (uvicorn real + Ollama falso que se apaga y vuelve) |
| R2 backend reiniciado | tras kill y tras cierre limpio persisten chats (con sus mensajes) y ajustes | `test_r2_*` |
| R3 archivo corrupto | `ui_state.json` ilegible: arranca y conserva una copia `ui_state.json.corrupt-<fecha>` (antes se perdía al guardar). `chats.db` ilegible: arranca en solo lectura y el archivo no se toca | `test_r3_*` |
| R4 disco casi lleno | ajustes: el valor anterior sigue y no queda `.tmp`; exportar: ni `.zip` a medias ni `.tmp`; liberado el espacio se puede copiar | `test_r4_*` |
| R5 actualización desde 1.1 | datos con la forma de 1.1 (conversaciones en `ui_state.json`, sin `chats.db`) migran sin pérdida (mensajes idénticos, no ASCII incluido), con copia previa íntegra; tres arranques no duplican; una caída a mitad se reintenta | `test_r5_*` (fixture mínima) y la batería completa de `tests/test_v10_qa10_migracion_1_1.py` (ver «Migración desde 1.1» abajo) |
| R6 restauración | la copia se restaura en otra instalación con copia de seguridad previa, sin borrar lo propio; una copia alterada (hash) o que no es zip se rechaza sin escribir | `test_r6_*` |
| R7 anonimizador | `scripts/qa10_anonimizar.py` conserva la forma y borra el contenido de una carpeta real (copia) para probar migraciones con datos reales | `test_r7_*` |

## Migración desde 1.1 con fixture generada por código real (`tests/test_v10_qa10_migracion_1_1.py`, 34 pruebas)
`scripts/qa10_fixture_1_1.py <carpeta>` construye una carpeta de datos «como la dejó la 1.1» ejecutando código del repositorio, no escribiéndola a mano:

| Parte | De dónde sale | Real o sintético |
|---|---|---|
| `ui_state.json`: conversaciones y ajustes | el frontend REAL (`frontend/src/stores/chat.js` y `settings.js`, ejecutados con Node por `scripts/qa10_fixture_1_1.mjs`) genera los PUT a `/api/uistate/<clave>` (`addUserMessage`, `startAssistantMessage`, `appendToken`, `finalizeMessage`, `beginEdit` → ramas, `archiveConversation`, `newConversation(proyecto)`, adjuntos, no ASCII); se reproducen contra el router REAL `routes/uistate.py` SIN `chat_store` (la 1.1 no tenía `chats.db`: guardaba la clave en el JSON) | forma y claves: real (del frontend de HOY). Textos: sintéticos |
| `memory.db` | el esquema base de 1.1 (`memory.store._BASE_SCHEMA` + índices, `user_version=0`, vectores JSON en `embedding`, `meta.embed_scheme = nomic-prefix-v1`); las migraciones 1–3 las aplica el arranque real | esquema: real. Filas y vectores (dim. 8): sintéticos |
| `memory_profile.json` | `MemoryProfile` real | real (formato actual) |
| Sin Node | se usa la instantánea `tests/fixtures/perfil_1_1/uistate_puts.json` (la misma salida capturada una vez; `--refrescar-instantanea` la regenera). Una prueba compara la forma de la instantánea con lo que genera el frontend hoy y avisa si divergen | |

Qué se prueba (todo en carpetas temporales): migración completa (objeto idéntico por conversación, copia previa íntegra, memoria 1→3 con vectores float32, perfil intacto, memoria sin tabla `meta`); idempotencia (3 arranques ⇒ mismas filas, mismos vectores, mismas copias); interrupciones reales (un proceso que muere con `os._exit` DENTRO de la transacción de importación y otro DENTRO de la migración 2 de memoria: no queda nada a medias y el siguiente arranque termina), caída entre importar y reescribir el JSON (no duplica) y migración de memoria que falla (se restaura desde la copia previa y se reintenta); datos corruptos (conversaciones con título/fecha/rol no escalares, entero que no cabe en SQLite, sustituto UTF-16 suelto, entradas raras, JSON que no es objeto, cortado, UTF-8 roto, vacío; vectores ilegibles; `memory.db` que no es SQLite); retroceso (una migración que borra datos y falla deja la base EXACTAMENTE como estaba y la copia previa es fiel y restaurable); esquema más nuevo no se toca.

### Correcciones que salieron de estas pruebas
1. `chats/store.py`: una sola conversación que SQLite no puede guardar (título que es un objeto, entero enorme, sustituto suelto…) hacía fallar TODA la importación: la app arrancaba en solo lectura y sin chats. Ahora `import_each` importa cada conversación en su transacción; las que no se pueden guardar se conservan íntegras en `ui_state.json` bajo `andromeda_conversations_no_importadas` (y la copia previa sigue ahí).
2. `chats/store.py` / `routes/uistate.py`: un `ui_state.json` que es JSON válido pero no un objeto (`[1,2,3]`, `"texto"`, `null`) tumbaba el arranque (`'list' object has no attribute 'get'`) o daba 500 en `GET /api/uistate`. Ahora se trata como ilegible (se conserva una copia `.corrupt-<fecha>`).

### Validar con un perfil 1.1 REAL (en tu equipo)
`scripts/qa10_validar_perfil_real.py <copia de tu carpeta de datos 1.1> [--informe informe_qa10] [--arranques 3]`
1. Cierra Andromeda y copia la carpeta de datos (macOS `~/Library/Application Support/Andromeda`; Linux `~/.local/share/Andromeda` o `~/.andromeda`; Windows `%APPDATA%\Andromeda`). El script no abre nunca la original.
2. Trabaja sobre una copia temporal (sin `mcp_secrets*`, `credentials*`, `security*`, `cloud_session*` ni `backups/`), arranca la app REAL N veces en un proceso aparte con entorno mínimo y sin Ollama, y comprueba: conversaciones y mensajes conservados con el mismo contenido (por huella), recuerdos, versiones de esquema, copia previa, modo solo lectura, memoria degradada, idempotencia y que la carpeta de origen quedó byte a byte igual.
3. El informe (`.md` y `.json`) solo trae recuentos, versiones y tiempos: sin títulos, mensajes, recuerdos ni rutas; es seguro pegarlo en una incidencia. Salida 0 = OK, 1 = hallazgos (H1…H9 en el informe), 2 = entrada inválida.
Probado aquí solo contra la fixture generada (no hay perfil 1.1 real en este contenedor).

## Correcciones que salieron de las pruebas
1. `routes/uistate.py`: un `ui_state.json` corrupto se descartaba en silencio y el siguiente guardado lo sobrescribía; ahora se conserva una copia.
2. `migrations/runner.py`: una `chats.db` que no es SQLite hacía caer el arranque entero; ahora pasa a solo lectura con mensaje y sin tocar el archivo.

## Límites honestos
- «Datos reales de 1.1»: no hay ninguno aquí. La fixture ya no se escribe a mano (ver arriba), pero sigue siendo sintética en lo que NO se puede saber sin un perfil real: los textos, el tamaño y la variedad
  de las conversaciones, adjuntos grandes, claves de `ui_state.json` que 1.1 escribía y hoy ya no existen, y el estado exacto de `memory.db` de 1.1.x (se reconstruye con el esquema base y `meta.embed_scheme` que el propio código de migración espera). El código de 1.1 no está en el repositorio
  (solo el frontend y el backend actuales y los docs de la 1.1.1): la forma de las conversaciones es la que escribe el frontend de HOY, que es un superconjunto de la de 1.1 (`--forma estricta` recorta a las claves que el almacén de chats ya trataba como conocidas: HIPÓTESIS).
  La validación definitiva es `scripts/qa10_validar_perfil_real.py` sobre una copia de un perfil 1.1 real, a hacer en el equipo del usuario.
- La recuperación del proveedor tiene un retraso por diseño de hasta 5 s (caché de fallo del resolvedor); es lo que se observa, no un fallo.
- Disco lleno simulado con `ENOSPC` inyectado en `fsync`/`writestr`; no se llenó un disco real ni se probó SQLite con `SQLITE_FULL`.
- Corrupción: solo cabecera ilegible y JSON cortado; no corrupción parcial dentro de una base SQLite válida.
