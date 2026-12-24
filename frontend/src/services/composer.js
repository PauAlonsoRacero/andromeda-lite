/** composer.js — lógica pura del cuadro de escritura: pegado largo → adjunto y cola de mensajes. */
export const LONG_PASTE = 8000
export const MAX_QUEUE = 5

/** ¿Un texto pegado debe convertirse en adjunto en vez de ir al cuadro? */
export const shouldAttachPaste = (text, limit = LONG_PASTE) => typeof text === 'string' && text.length > limit

/** Recorta al tope por archivo y al espacio total que queda. Devuelve {text, cut}. */
export function clampPaste(text, perFile, room) {
  const max = Math.max(0, Math.min(perFile, room))
  return { text: text.slice(0, max), cut: text.length > max }
}

/** Añade a la cola (sin vacíos ni duplicados seguidos, con tope). Devuelve {queue, added}. */
export function enqueue(queue, text, max = MAX_QUEUE) {
  const v = String(text || '').trim()
  if (!v || queue.length >= max || queue.at(-1) === v) return { queue, added: false }
  return { queue: [...queue, v], added: true }
}

/** Saca el primero. Devuelve {next, queue}. */
export const dequeue = (queue) => ({ next: queue[0] ?? null, queue: queue.slice(1) })

// ── UX-010: cola visible sobre el compositor ────────────────────────────────────────────────────────────────────────
/** Cambia el texto del elemento `i` (vacío = lo quita). */
export function editQueued(queue, i, text) {
  const v = String(text ?? '').trim()
  if (i < 0 || i >= queue.length) return queue
  return v ? queue.map((q, j) => (j === i ? v : q)) : queue.filter((_, j) => j !== i)
}
/** «Enviar ahora»: saca el elemento `i` (para enviarlo ya) y deja el resto en su orden. */
export const takeQueued = (queue, i) => ({ next: queue[i] ?? null, queue: queue.filter((_, j) => j !== i) })

const QKEY = (conv) => `andromeda_queue_${conv}`
/** La cola es FIFO y persiste por conversación; en incógnito no se guarda nada (y lo guardado de esa clave se borra). */
export function saveQueue(conv, queue, { incognito = false, store = globalThis.localStorage } = {}) {
  if (!conv || !store) return false
  try {
    if (incognito || !queue.length) { store.removeItem?.(QKEY(conv)); return !incognito }
    store.setItem(QKEY(conv), JSON.stringify(queue.slice(0, MAX_QUEUE)))
    return true
  } catch { return false }
}
export function loadQueue(conv, { incognito = false, store = globalThis.localStorage } = {}) {
  if (!conv || incognito || !store) return []
  try { const v = JSON.parse(store.getItem(QKEY(conv)) || '[]'); return Array.isArray(v) ? v.filter(x => typeof x === 'string').slice(0, MAX_QUEUE) : [] } catch { return [] }
}
