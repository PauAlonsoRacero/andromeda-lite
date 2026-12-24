/** permmode.js — CODE-03: modos de permisos de Code. Lógica pura; el motor real decide qué se permite (backend/app/agent/permission_matrix.py). */
export const MODES = ['ask', 'accept_edits', 'auto', 'plan']
const KEY = { ask: 'code.perm_ask', accept_edits: 'code.perm_accept', auto: 'code.perm_auto', plan: 'code.perm_plan' }

/** Cualquier valor desconocido cae al más prudente (pedir); `accept` es el alias antiguo. */
export function normalize(m) {
  if (m === 'accept') return 'accept_edits'
  return MODES.includes(m) ? m : 'ask'
}
export function cycle(m, dir = 1) {
  const i = MODES.indexOf(normalize(m))
  return MODES[(i + (dir < 0 ? -1 : 1) + MODES.length) % MODES.length]
}
export const labelKey = (m) => KEY[normalize(m)]
export const descKey = (m) => KEY[normalize(m)] + '_d'
export const writesAllowed = (m) => normalize(m) !== 'plan'

/** CC-09: ¿es Mayús+Tab (ciclo de modo)? Solo se usa DENTRO del compositor (fuera, Mayús+Tab sigue siendo «campo anterior»). */
export const isCycleKey = (e) => !!e && e.key === 'Tab' && e.shiftKey && !e.ctrlKey && !e.altKey && !e.metaKey && !e.isComposing
/** Manejador para el compositor: cicla ask → accept_edits → auto → plan. Nunca llega a «saltar permisos»: no existe. Devuelve true si actuó. */
export function handleCycleKey(e, current, set) {
  if (!isCycleKey(e)) return false
  e.preventDefault()
  set(cycle(current))
  return true
}
