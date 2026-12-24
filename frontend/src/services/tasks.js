// tasks.js — panel de tareas (CODE-08): puro y probado con node --test.
const ORDER = { waiting_approval: 0, running: 1, error: 2, interrupted: 3, cancelled: 4, done: 5 }

/** Clave i18n del estado de una tarea. */
export function statusKey(job) {
  const s = job?.status
  return ORDER[s] === undefined ? 'running' : s
}

/** «3/12» si hay máximo conocido; «3» si no. */
export function budgetLabel(job) {
  const b = job?.budget || {}
  const n = Number(b.rounds) || 0
  return b.max_rounds ? `${n}/${b.max_rounds}` : String(n)
}

/** Fracción 0..1 del presupuesto de rondas usado (null si no se conoce el máximo). */
export function budgetFraction(job) {
  const b = job?.budget || {}
  if (!b.max_rounds) return null
  return Math.max(0, Math.min(1, (Number(b.rounds) || 0) / Number(b.max_rounds)))
}

/** Activas primero (las que esperan al usuario arriba), luego recientes. */
export function sortTasks(jobs) {
  return [...(jobs || [])].sort((a, b) => (ORDER[statusKey(a)] - ORDER[statusKey(b)]) || ((b.created || 0) - (a.created || 0)))
}

export const canCancel = (job) => !!job && job.cancellable === true

/** ¿Hay algo vivo que merezca seguir sondeando? */
export const hasActive = (jobs) => (jobs || []).some(j => j.cancellable)

/** NEW-47: valor medido de la consola («12 s», «1.2k») o null si es desconocido (la interfaz dice «desconocido», nunca inventa). */
export function measured(m, kind = 'n') {
  if (!m || m.source !== 'measured' || m.value === null || m.value === undefined) return null
  const v = Number(m.value)
  if (kind === 's') return v < 60 ? `${Math.round(v)} s` : `${Math.floor(v / 60)} min ${Math.round(v % 60)} s`
  if (kind === 'cost') return `${v.toFixed(2)} ${m.currency || ''}`.trim()
  return v >= 1000 ? `${(v / 1000).toFixed(1)}k` : String(v)
}

/** NEW-47: índice id → elemento de la consola. */
export const consoleIndex = (view) => Object.fromEntries(((view && view.items) || []).map(i => [i.id, i]))
