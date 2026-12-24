/**
 * modelState.js — MOD-04: cliente único del estado del modelo (`GET /api/inference/state`) y su descripción en claves i18n.
 * Todo el que muestre «cómo está el modelo» (SysIndicator, InferenceHealth) pasa por aquí: nadie calcula su propio estado.
 */
export const STATES = ['absent', 'loading', 'ready', 'degraded', 'error']
const DOT = { absent: 'red', loading: 'amber', ready: 'green', degraded: 'amber', error: 'red' }
const FALLBACK = { state: 'absent', cause: 'provider_down', action: 'start_provider', model: '', switch: null, params: {} }

/** Normaliza lo que llega (o la ausencia de respuesta del propio backend → «absent»). Nunca lanza. */
export function normalize(raw) {
  if (!raw || typeof raw !== 'object' || !STATES.includes(raw.state)) return { ...FALLBACK }
  return { ...FALLBACK, ...raw, params: raw.params || {}, switch: raw.switch && raw.switch.to ? raw.switch : null }
}

/** Claves i18n y punto de color de un estado: la interfaz solo traduce, no decide. */
export function describe(s) {
  const n = normalize(s)
  return {
    state: n.state,
    dot: DOT[n.state],
    stateKey: `modelstate.${n.state}`,
    causeKey: `modelstate.cause_${n.cause}`,
    actionKey: n.action && n.action !== 'none' ? `modelstate.action_${n.action}` : '',
    switchKey: n.switch ? `modelstate.switch_${n.switch.reason}` : '',
    model: n.model,
    params: n.params,
    switch: n.switch,
  }
}

export async function fetchModelState(model = '', { loading = false } = {}) {
  try {
    const q = new URLSearchParams()
    if (model) q.set('model', model)
    if (loading) q.set('loading', 'true')
    const r = await fetch(`/api/inference/state${q.toString() ? `?${q}` : ''}`)
    return normalize(r.ok ? await r.json() : { state: 'error', cause: 'provider_error', action: 'retry' })
  } catch {
    return normalize(null)         // ni siquiera responde el backend de la app: «ausente», con la acción de arrancar
  }
}
