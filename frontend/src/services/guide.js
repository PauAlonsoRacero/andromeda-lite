/**
 * guide.js — Guía de tareas (UI-06). Lógica pura: filtrar por texto y por lo que necesita cada tarea.
 * Los datos (qué herramienta usa cada ejemplo, qué necesita) viven en guidetasks.json y los verifica tests/test_v10_ui06_guia.py.
 */
export const NEEDS = ['none', 'file', 'project', 'net']
const norm = (s) => String(s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '')

/** tasks: lista de guidetasks.json · q: texto de búsqueda · tr: función (clave) → texto traducido. */
export function filtrar(tasks, q, tr) {
  const w = norm(q).split(/\s+/).filter(Boolean)
  if (!w.length) return tasks
  return tasks.filter((k) => {
    const hay = norm([tr(`guide2.${k.id}_t`), tr(`guide2.${k.id}_d`), tr(`guide2.${k.id}_l`), k.prompt ? tr(`guide2.${k.id}_p`) : ''].join(' '))
    return w.every((x) => hay.includes(x))
  })
}

// ── PMN-032: demo SINTÉTICA de memoria (corrección y olvido) y estado de funciones ──────────────────────────────────────────────────────
// Todo ocurre en memoria local de la demo: no llama al backend de memoria, no lee ni escribe recuerdos reales y no concede nada.
// Las respuestas SOLO salen de lo guardado en la demo (no se inventa un dato nuevo): lo olvidado no se puede recuperar.
export const GUIDE_STATES = ['roadmap', 'implemented', 'wired', 'tested']
/** Texto de estado honesto: lo «probado» es simulado; en SO real nunca se afirma. */
export const stateRank = (s) => Math.max(0, GUIDE_STATES.indexOf(s))

export function demoInit() { return { items: [], forgotten: 0 } }

/** Aplica un paso del guion. Devuelve { state, out } donde out es null o {kind:'answer'|'none', fact?, from?}. Puro. */
export function demoStep(state, step) {
  const items = state.items.map((i) => ({ ...i, history: [...i.history] }))
  if (step.op === 'remember') { items.push({ fact: String(step.fact), history: [] }); return { state: { ...state, items }, out: null } }
  const it = items[step.index]
  if (step.op === 'correct') {
    if (!it) return { state, out: null }
    it.history.push(it.fact); it.fact = String(step.fact)
    return { state: { ...state, items }, out: null }
  }
  if (step.op === 'forget') {
    if (!it) return { state, out: null }
    items.splice(step.index, 1)                       // se borra también su historia: olvidar no deja una copia consultable
    return { state: { items, forgotten: state.forgotten + 1 }, out: null }
  }
  if (step.op === 'ask') {
    const last = items[items.length - 1]
    if (!last) return { state, out: { kind: 'none' } }
    if (step.mode === 'previous') return last.history.length ? { state, out: { kind: 'answer', fact: last.history[last.history.length - 1], from: 'previous' } } : { state, out: { kind: 'none' } }
    return { state, out: { kind: 'answer', fact: last.fact, from: 'current' } }
  }
  return { state, out: null }
}

export function demoRun(script, upTo = script.length) {
  let st = demoInit()
  const frames = []
  for (const step of script.slice(0, upTo)) { const r = demoStep(st, step); st = r.state; frames.push({ step, out: r.out, count: st.items.length }) }
  return { state: st, frames }
}
