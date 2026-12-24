// prompthistory.js — CC-27: historial del compositor (↑/↓ para recorrer, Ctrl+R para buscar hacia atrás) y borradores por conversación.
// Lógica pura (sin DOM): se prueba con `node --test`. En incógnito NO se guarda nada y lo que hubiera se ignora.
// Un comando «!…» o «/…» se guarda como cualquier otro texto: el historial solo devuelve TEXTO al cuadro; nunca lo envía ni lo ejecuta.
export const HISTORY_MAX = 200
export const ENTRY_MAX = 8000
const HKEY = 'andromeda_prompt_history'
const DKEY = (conv) => `andromeda_draft_${conv}`

/** Añade al final (más reciente). Sin vacíos, sin repetir el último, con tope; mueve un repetido antiguo al final. */
export function pushHistory(list, text, max = HISTORY_MAX) {
  const v = String(text ?? '').trim().slice(0, ENTRY_MAX)
  if (!v) return list
  if (list.at(-1) === v) return list
  const next = list.filter((x) => x !== v)
  next.push(v)
  return next.length > max ? next.slice(next.length - max) : next
}

/**
 * Navegación estilo shell. `state` = { idx: -1 (fuera del historial) | n, draft: texto que había }.
 * prev(list, state, current) → { text, state } (o null si no hay nada más antiguo). next(...) vuelve hacia el borrador.
 */
export const startNav = () => ({ idx: -1, draft: '' })
export function prev(list, state, current) {
  if (!list.length) return null
  if (state.idx === -1) return { text: list.at(-1), state: { idx: list.length - 1, draft: String(current ?? '') } }
  if (state.idx <= 0) return null
  return { text: list[state.idx - 1], state: { ...state, idx: state.idx - 1 } }
}
export function next(list, state) {
  if (state.idx === -1) return null
  if (state.idx >= list.length - 1) return { text: state.draft, state: startNav() }
  return { text: list[state.idx + 1], state: { ...state, idx: state.idx + 1 } }
}

/** Búsqueda hacia atrás (Ctrl+R repetido = el siguiente más antiguo). `from` = índice del último acierto (o list.length). */
export function searchBack(list, query, from = list.length) {
  const q = String(query ?? '').trim().toLowerCase()
  if (!q) return -1
  for (let i = Math.min(from, list.length) - 1; i >= 0; i--) if (list[i].toLowerCase().includes(q)) return i
  return -1
}

/** ¿Las flechas deben recorrer el historial? Solo con el cuadro vacío o el cursor en la primera/última línea, y sin menús abiertos. */
export function canNavigate(e, { value, selStart, selEnd, menuOpen = false, composing = false, navigating = false }) {
  if (menuOpen || composing || e.shiftKey || e.altKey || e.ctrlKey || e.metaKey) return false
  if (selStart !== selEnd) return false
  if (e.key === 'ArrowUp') return navigating || !value || !String(value).slice(0, selStart).includes('\n')
  if (e.key === 'ArrowDown') return navigating || !String(value).slice(selEnd).includes('\n')
  return false
}

export function saveHistory(list, { incognito = false, store = globalThis.localStorage } = {}) {
  if (!store) return false
  try {
    if (incognito) return false
    store.setItem(HKEY, JSON.stringify(list.slice(-HISTORY_MAX)))
    return true
  } catch { return false }
}
export function loadHistory({ incognito = false, store = globalThis.localStorage } = {}) {
  if (incognito || !store) return []
  try { const v = JSON.parse(store.getItem(HKEY) || '[]'); return Array.isArray(v) ? v.filter((x) => typeof x === 'string').slice(-HISTORY_MAX) : [] } catch { return [] }
}

/** Borrador por conversación: lo escrito y no enviado. En incógnito no se guarda y se borra el que hubiera. */
export function saveDraft(conv, text, { incognito = false, store = globalThis.localStorage } = {}) {
  if (!conv || !store) return false
  try {
    const v = String(text ?? '')
    if (incognito || !v.trim()) { store.removeItem?.(DKEY(conv)); return false }
    store.setItem(DKEY(conv), v.slice(0, ENTRY_MAX))
    return true
  } catch { return false }
}
export function loadDraft(conv, { incognito = false, store = globalThis.localStorage } = {}) {
  if (!conv || incognito || !store) return ''
  try { return String(store.getItem(DKEY(conv)) || '').slice(0, ENTRY_MAX) } catch { return '' }
}
export const clearDraft = (conv, { store = globalThis.localStorage } = {}) => { try { store?.removeItem?.(DKEY(conv)) } catch { /* sin almacenamiento */ } }

/**
 * `!comando`: el texto que empieza por «!» es una orden DE LA PERSONA para su terminal, no un mensaje al agente. Esta función solo lo
 * clasifica; NO ejecuta y NO aprueba nada: el resultado declara `approves:false`. Quien lo ejecute lo hace por el terminal del panel
 * (con sus propias reglas), nunca como respuesta a una aprobación del agente.
 */
export function parseBang(text) {
  const m = /^!(?!!)\s*(\S[\s\S]*)$/.exec(String(text ?? '').trim())
  if (!m) return { kind: 'text', approves: false }
  const command = m[1].trim()
  return command.length > 4000 ? { kind: 'text', approves: false } : { kind: 'shell', command, approves: false }
}
