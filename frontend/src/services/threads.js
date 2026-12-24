/**
 * threads.js — Lógica pura de los HILOS de Andromeda Code (como los de Claude Code). Sin DOM ni red: estados, orden, lista de
 * pasos, tarjetas de decisión, quién habla en cada mensaje y cada cuánto se vuelve a preguntar. Se prueba con node --test.
 */
export const STATES = ['queued', 'working', 'blocked', 'review_ready', 'done', 'failed', 'stopped']
const ATTENTION = { blocked: 0, review_ready: 1, failed: 2, working: 3, queued: 4, stopped: 5, done: 6 }
export const REMINDER_DAYS = [1, 3, 7]

/** Clave i18n del estado visible. */
export const stateKey = (s) => `thr.st_${STATES.includes(s) ? s : 'queued'}`

/** ¿Necesita a la persona? (bloqueado, listo para revisar, falló o venció el recordatorio) */
export const needsYou = (t) => !!t && !t.resolved && (['blocked', 'review_ready', 'failed'].includes(t.state) || !!t.reminder_due)

/** Orden de la lista: lo que te necesita arriba, después lo que trabaja, y lo resuelto al final. */
export function sortThreads(list) {
  return [...(list || [])].filter(Boolean).sort((a, b) =>
    (!!a.resolved - !!b.resolved) || ((ATTENTION[a.state] ?? 9) - (ATTENTION[b.state] ?? 9)) || ((b.updated || 0) - (a.updated || 0)))
}

/** Número para la insignia de la pestaña «Hilos». */
export const attentionCount = (list) => (list || []).filter(needsYou).length

/** «✓ paso» → {state: done|current|pending, text}. La cabecera (líneas sin marca) va aparte. */
export function parseChecklist(text) {
  const head = []
  const steps = []
  for (const raw of String(text || '').split('\n')) {
    const l = raw.trim()
    const m = /^([✓✱○])\s+(.*)$/.exec(l)
    if (m) steps.push({ state: m[1] === '✓' ? 'done' : m[1] === '✱' ? 'current' : 'pending', text: m[2] })
    else if (l && !steps.length) head.push(l)
  }
  return { title: head.join(' '), steps }
}

/** Quién habla: la persona, el agente del hilo, otro agente (dato, sin autoridad) o el sistema. */
export function speaker(m) {
  if (!m) return 'system'
  if (m.author === 'user') return 'you'
  if (m.author === 'agent') return m.kind === 'decision' ? 'decision' : 'agent'
  if (m.author === 'coordinator' || m.author === 'thread') return 'relay'
  return m.kind === 'error' ? 'error' : 'system'
}

/** Estado de una tarjeta de decisión: open | answered | withdrawn. */
export function decisionState(m) {
  const d = (m && m.data) || {}
  if (d.chosen !== null && d.chosen !== undefined) return 'answered'
  if (d.withdrawn) return 'withdrawn'
  return 'open'
}

/** Cada cuánto se pregunta por un hilo (ms): rápido mientras trabaja, lento si está quieto. */
export const pollMs = (t) => (t && ['working', 'queued'].includes(t.state) ? 1500 : 6000)

/** Título por defecto a partir de la tarea: las primeras palabras, sin puntuación final (3-6 palabras). */
export function titleFrom(task) {
  const w = String(task || '').replace(/\s+/g, ' ').trim().split(' ').filter(Boolean).slice(0, 6)
  const s = w.join(' ').replace(/[.,;:!?¿¡]+$/u, '')
  return s ? s[0].toUpperCase() + s.slice(1) : ''
}

/** Cuerpo para crear un hilo desde la sesión de Code actual (misma carpeta, modelo y opciones de la sesión). */
export function createBody({ folderId, task, title, model, parent, opts, isolation }) {
  return { folder_id: folderId, task: String(task || '').trim(), title: String(title || '').trim() || titleFrom(task), model: model || '',
           parent: parent || '', opts: opts || {}, ...(isolation === 'worktree' ? { isolation } : {}) }
}

/** Texto del error de la API de hilos → clave i18n (si la conocemos). */
export const errKey = (body) => (body && typeof body.error_key === 'string' && body.error_key.startsWith('thr.e_') ? body.error_key : 'thr.e_generic')

/** Columnas del tablero, en el orden en que avanza un hilo. */
export const FLOW = ['queued', 'planning', 'running', 'in_review', 'done']
export const flowOf = (t) => (t?.resolved ? 'done' : FLOW.includes(t?.flow) ? t.flow : 'queued')
/** Lo que se lee del estado: la fase, salvo que el hilo te necesite, haya fallado o esté parado. */
export const flowKey = (t) => (['blocked', 'failed', 'stopped'].includes(t?.state) ? stateKey(t.state) : `thr.flow_${flowOf(t)}`)
export function boardColumns(rows) {
  const cols = Object.fromEntries(FLOW.map(k => [k, []]))
  for (const r of rows || []) cols[flowOf(r)].push(r)
  cols.done = cols.done.slice(0, 20)
  return cols
}

export function threadGroups(rows, query = '', parent = null) {
  const clean = s => String(s || '').normalize('NFD').replace(/\p{M}/gu,'').toLowerCase()
  const q = clean(query.trim())
  const groups = { waiting: [], active: [], finished: [], resolved: [] }
  for (const row of rows) {
    if (parent !== null && row.parent !== parent) continue
    if (q && !clean([row.title,row.preview,row.checklist].join(' ')).includes(q)) continue
    const key = row.resolved ? 'resolved' : needsYou(row) ? 'waiting'
      : ['working','queued'].includes(row.state) ? 'active' : 'finished'
    groups[key].push(row)
  }
  return groups
}

/** Mensajes ya pintados que no han cambiado conservan su objeto: el sondeo no vuelve a montar las tarjetas ni recarga sus portadas. */
export function stableMessages(prev, next) {
  const old = new Map((prev || []).map(m => [m.id, m]))
  return (next || []).map(m => { const o = old.get(m.id); return o && JSON.stringify(o) === JSON.stringify(m) ? o : m })
}
