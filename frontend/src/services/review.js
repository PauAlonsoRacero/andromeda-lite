/** review.js — CODE-06: revisión por archivo y por bloque de los cambios de un turno (lógica pura). El servidor garantiza que rechazar restaura exactamente. */
const FILE_STATES = ['accepted', 'rejected', 'partial', 'mixed']
export function fileState(f) {
  const r = f?.review
  if (FILE_STATES.includes(r)) return r
  return f?.conflict ? 'conflict' : 'pending'
}
export function reviewBody(path, action, force = false) {
  if (action !== 'accept' && action !== 'reject') throw new Error('acción de revisión no válida')
  return action === 'reject' && force ? { path, action, force: true } : { path, action }
}
/** Qué hace la interfaz con la respuesta: 409 = el archivo se editó a mano → confirmar antes de forzar (se guarda tu versión). */
export function nextAction({ status, data }) {
  if (status === 409 && (data?.conflicts || []).length) return 'confirm_force'
  return status >= 200 && status < 300 ? 'done' : 'error'
}
/** Un archivo con `review` accepted|rejected|mixed ya está resuelto; pending|partial|conflict aún admiten acciones de archivo. */
export function summaryParts(s) {
  const total = s?.files || 0, pending = s?.pending || 0, partial = s?.partial || 0
  const reviewed = total - pending - partial
  return { total, reviewed, pending: pending + partial, allDone: total > 0 && pending === 0 && partial === 0 }
}

/** El archivo se revisa por bloques cuando el servidor trae su lista; si no (`hunks: null`) solo por archivo. */
export function hasHunks(f) { return Array.isArray(f?.hunks) && f.hunks.length > 0 }
/** Cuerpo de la petición para UN bloque (el id lo da el servidor y vale solo para esa versión del archivo). */
export function hunkBody(path, hunkId, action) {
  if (action !== 'accept' && action !== 'reject') throw new Error('acción de revisión no válida')
  if (!hunkId || typeof hunkId !== 'string') throw new Error('falta el id del bloque')
  return { path, action, hunk: hunkId }
}
/** Resultado de revisar un bloque: done · conflict (editado a mano: no se puede por bloque) · stale (recargar) · unsupported (solo archivo entero) · error. */
export function hunkOutcome({ status, data }) {
  if (status >= 200 && status < 300) return 'done'
  const k = data?.error_key
  if (status === 409 && k === 'err.code_hunk_stale') return 'stale'
  if (status === 409) return 'conflict'
  if (status === 400 && k === 'err.code_hunk_unsupported') return 'unsupported'
  return 'error'
}
/** Qué mensaje da la acción hecha sobre un bloque: 'rejected' | 'accepted' | 'reapplied' (aceptar uno que estaba rechazado). */
export function hunkDoneKey(prevState, action) {
  if (action === 'reject') return 'rejected'
  return prevState === 'rejected' ? 'reapplied' : 'accepted'
}
/** Acciones que ofrece un bloque según su estado: pendiente y aceptado se pueden aceptar/rechazar; el rechazado solo volver a aplicar. */
export function hunkActions(state) {
  return state === 'rejected' ? ['accept'] : state === 'accepted' ? ['reject'] : ['accept', 'reject']
}
/** Teclado con el foco en un bloque: A acepta, R rechaza, ↑/K anterior, ↓/J siguiente. Con modificadores no se hace nada (no pisa atajos del sistema). */
export function hunkKeyAction(e) {
  if (!e || e.ctrlKey || e.metaKey || e.altKey) return null
  const k = String(e.key || '').toLowerCase()
  if (k === 'a') return 'accept'
  if (k === 'r') return 'reject'
  if (k === 'arrowdown' || k === 'j') return 'next'
  if (k === 'arrowup' || k === 'k') return 'prev'
  return null
}
/** Índice del bloque que recibe el foco al moverse (sin dar la vuelta). */
export function nextHunkIndex(current, count, dir) {
  if (!count) return -1
  const n = dir === 'next' ? current + 1 : current - 1
  return Math.min(count - 1, Math.max(0, n))
}

const SEVERITY = { high: 0, medium: 1, low: 2 }
/** Hallazgos: primero los abiertos y, entre ellos, los más graves. */
export const sortFindings = (list) => [...(list || [])].sort((a, b) => ((a.state !== 'open') - (b.state !== 'open')) || ((SEVERITY[a.severity] ?? 3) - (SEVERITY[b.severity] ?? 3)))
/** Un turno se reconoce por lo que cambió: «calc.py, nota.md +2». */
export function turnTitle(files) {
  const names = (files || []).map(f => String(f).split('/').pop())
  return names.slice(0, 2).join(', ') + (names.length > 2 ? ` +${names.length - 2}` : '')
}
