/** cachePenalty.js — CC-24: aviso previo al cambiar de modelo a mitad de tarea (la caché KV del modelo anterior no sirve al nuevo).
 *  Lógica pura; el servidor estima con lo MEDIDO del modelo destino (POST /api/cc/model-switch/estimate) y nunca inventa segundos. */

/** Cuerpo de la estimación: tokens ya conocidos o mensajes para estimarlos en el servidor. */
export function estimateBody({ from, to, messages = [], promptTokens = null, targetLoaded = null }) {
  const b = { from_model: from || '', to_model: to || '', target_loaded: typeof targetLoaded === 'boolean' ? targetLoaded : null }
  if (Number.isInteger(promptTokens)) b.prompt_tokens = promptTokens
  else b.messages = (messages || []).filter(m => !m.streaming && m.content).map(m => ({ role: m.role, content: m.content }))
  return b
}
/** ¿Hay que avisar antes de cambiar? Solo si aplica y la penalización no es despreciable (o no se puede medir). */
export const shouldWarn = (est) => !!est && est.applies === true && est.notify !== false
/** Claves i18n y parámetros del aviso: la interfaz solo traduce. `kind`: measured (con segundos) o unmeasured (solo tokens). */
export function warningParts(est) {
  if (!shouldWarn(est)) return null
  const measured = est.basis === 'measured' && typeof est.seconds === 'number'
  return { key: measured ? 'pmn.cp_warn_measured' : 'pmn.cp_warn_unmeasured', params: { tokens: est.reprocess_tokens, seconds: measured ? est.seconds : null, load: est.load_seconds ?? null }, loadUnknown: !!est.load_unknown }
}
/** Cuerpo para registrar la penalización real del primer turno tras el cambio (campos del meter). */
export const measureBody = (estimate, firstTurn, incognito = false) => ({ estimate, first_turn: { prompt_eval_count: firstTurn?.prompt_eval_count || 0, prompt_eval_ms: firstTurn?.prompt_eval_ms || 0, load_ms: firstTurn?.load_ms || 0 }, incognito: !!incognito })
