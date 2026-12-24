# Proveedores de modelos (P21)

`backend/app/providers/`: un contrato (`ModelProvider`) y dos implementaciones.

| Proveedor | Para qué | API |
|---|---|---|
| `OllamaProvider` | Por defecto (127.0.0.1:11434, la URL que resuelve `ollama_resolver`) | `/api/chat`, `/api/embed`, `/api/show`, `/api/tags`, `/api/ps`, `/api/version` |
| `OpenAICompatProvider` | LM Studio, llama.cpp server, vLLM, llama-swap, LiteLLM | `/v1/chat/completions` (con herramientas y streaming), `/v1/embeddings`, `/v1/models` |

- **Siempre `num_ctx`** (hardware + perfil de carga fijo del modelo) y `keep_alive`; nunca `think` y `format` en la misma petición.
- **Reintentos** solo ante errores de conexión (0,5 s, 1 s); los demás errores llegan como `ProviderError` con un mensaje para el usuario.
- **Cliente HTTP compartido** (`inference/ollama_http.session()`).
- **Local por defecto.** `config/providers.yaml` añade proveedores; uno remoto exige `confirmed_remote: true`. La clave se guarda en Conectores (llavero) y se referencia por nombre (`api_key_name`); nunca se registra.
- Selección: `get_provider("modelo")` → el proveedor que lista ese modelo, o `proveedor/modelo`, o Ollama.

**Migración por fases.** Ya usan el proveedor: el chat con herramientas (`mcp/executor._call_model`). Siguen con su propia llamada HTTP (misma URL única, B5): `core/executor.py`, `core/streaming.py`, compactación, memoria y las rutas de modelos; se migran por bloques con su test, porque tienen manejo de errores propio (modelo no encontrado, Ollama caído) que hay que conservar.

## Estado 11-nov-2026 (P21)
Migrados: núcleo (`providers/*`), chat con herramientas (`routes/chat*.py`), compactación (`core/compaction.py`).
**Excepciones mantenidas a propósito (manda el código):**
- `memory/embeddings.py`: usa `/api/embed` con respaldo `/api/embeddings` (servidores antiguos) y semántica de 404 → 5 min
  sin embeddings; la capa de proveedores no distingue hoy esos códigos sin añadir estado. Migrarlo exige exponer `status` en
  `embed()` y mover ahí la lógica de respaldo: ganancia nula para el usuario, riesgo de regresión en RAG/memoria.
- `core/streaming.py`: captura `usage` (P41), escalados y reanudación; el proveedor no tiene aún API de streaming con esos
  metadatos.
- `core/executor.py`: reintentos de conexión propios y `format`/herramientas P13; se migrará junto con streaming.

## Frontera de privacidad de los remotos (NEW-29/NEW-30, lote P3)
`ProviderRegistry.add` envuelve cada proveedor remoto confirmado en `providers/gate.GatedProvider` (un Ollama declarado en
otra máquina también cuenta como remoto). Por cada `chat`/`stream`/`embed`:
- `netpolicy.guard("proveedor remoto", …)`: el modo «Sin red» y la lista de salida también valen para los remotos (antes no).
- `providers/sensitivity.classify`: S1 sale igual; S2 sale con marcadores `[[EMAIL_1]]`, `[[NAME_1]]`…; S3 (claves, rutas de
  credenciales, nóminas, IBAN, tarjetas, documentos de identidad) se cambia por un marcador en el historial y, si es el
  último mensaje, la llamada se rechaza con `SensitivityBlocked` (`error_key: err.sensitive_local_only`). También se
  revisan los argumentos de llamadas a herramientas, los resultados de herramientas y el contenido partido entre mensajes.
  Las imágenes no se inspeccionan: no salen. Lo ambiguo («confidencial», «nómina» sin datos) va al juez local
  `ANDROMEDA_PRIVACY_JUDGE_MODEL` (Ollama local); sin juez, se queda en local.
- `providers/pseudonym`: mapa valor↔marcador con ámbito `conversation_scope(id)`, cifrado AES-256-GCM en
  `<datos>/privacy/pseudonyms/<sha256>.bin` (clave `PSEUDONYM_MAP_KEY` en el almacén de secretos; sin almacén, efímera).
  Sin ámbito, el mapa vive solo durante la llamada. `forget(id)` lo borra. La respuesta, el stream y los argumentos de
  herramientas se restauran; una llamada con un marcador desconocido se descarta (`raw.pseudonym_rejected_calls`).
- Registro: `sensitivity.decisions()` y el panel de red guardan nivel, tipos, recuentos y acción; nunca contenido ni mapa.
- Límites: defensa parcial (un nombre sin indicio o un secreto sin forma conocida pueden pasar); `core/streaming.py` y
  `core/executor.py` siguen hablando solo con el Ollama configurado (no son remotos por la capa de proveedores).
- Rollback: quitar el envoltorio en `registry.add` (dos líneas); los mapas cifrados se pueden borrar sin pérdida (solo
  impiden restaurar marcadores de turnos anteriores).
