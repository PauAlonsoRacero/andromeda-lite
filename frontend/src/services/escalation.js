/** escalation.js — 15.8a: aceptar la sugerencia de subir un escalón. Descarga el modelo anterior (Lite = uno cada vez) y fuerza el siguiente. */
export const FORCE_MODEL = 'palette:force-model'      // el mismo nombre que FORCE_MODEL_EVENT de CommandPalette.jsx (lo comprueba un test)

export async function acceptEscalation(s, emitFn, fetchFn = globalThis.fetch) {
  if (!s?.to_model) return false
  try {
    if (s.from_model) await fetchFn('/api/models/unload', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ models: [s.from_model] }) })
  } catch { /* si no se pudo descargar, Ollama lo liberará por keep_alive; el cambio de modelo sigue */ }
  emitFn(FORCE_MODEL, s.to_model)
  return true
}
