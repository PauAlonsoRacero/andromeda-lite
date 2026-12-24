/** plancard.js — CODE-04: lógica pura de la tarjeta de plan (el servidor guarda la huella; aquí solo estado y texto). */
const STEP = /^\s*(?:\d+[.)]|[-*•])\s+(.*\S)\s*$/

/** Misma normalización que `plan_approval.normalize` del servidor. */
export function normalize(text) {
  return String(text || '').replace(/\r/g, '').split('\n').map(l => l.trim().split(/\s+/).join(' ')).filter(Boolean).join('\n')
}
export function parseSteps(text) {
  return String(text || '').split('\n').map(l => STEP.exec(l)).filter(Boolean).map(m => m[1])
}
export const toText = (steps) => steps.map((s, i) => `${i + 1}. ${s}`).join('\n')
export const isEdited = (proposed, current) => normalize(proposed) !== normalize(current)

/** ¿Este turno terminó con una propuesta de plan que se pueda aprobar? Solo en modo plan y sin error. Si el modelo escribió prosa
 * (sin lista numerada) la propuesta es igualmente el texto completo: `steps` queda vacío y la tarjeta lo muestra tal cual. */
export function proposalOf({ permission, status, text }) {
  if (permission !== 'plan' || status === 'error' || status === 'cancelled') return null
  if (!normalize(text)) return null
  return { text: String(text), steps: parseSteps(text) }
}

/** proposed (sin decidir) · edited (cambiado, pendiente de nueva aprobación) · approved · rejected */
export function cardState(card, current) {
  const s = card?.decision?.status
  if (s === 'approved' || s === 'rejected') return s
  return isEdited(card?.text, current) ? 'edited' : 'proposed'
}
