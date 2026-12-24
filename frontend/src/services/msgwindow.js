/**
 * msgwindow.js — Ventana de renderizado de la lista de mensajes (3-dic, hallazgo 1.1).
 * Un chat de miles de mensajes monta miles de burbujas (Markdown saneado + decenas de miles de nodos). Se pinta solo la cola
 * (los últimos WINDOW_SIZE) y un botón «mostrar más» amplía por lotes. El inicio se ancla por ID del primer mensaje visible:
 * al llegar mensajes nuevos la ventana CRECE por abajo y no se desplaza (no salta el scroll de quien lee más arriba).
 */
export const WINDOW_SIZE = 200          // mensajes visibles al abrir un chat largo
export const WINDOW_SLACK = 60          // hasta WINDOW_SIZE + SLACK se pinta todo (no compensa ocultar 10 mensajes)
export const WINDOW_STEP = 200          // mensajes que se añaden por cada «mostrar más»

/** Índice del primer mensaje a pintar. `firstId`: ancla actual (o null). Devuelve { start, firstId } con el ancla a recordar. */
export function windowStart(messages, firstId, { size = WINDOW_SIZE, slack = WINDOW_SLACK } = {}) {
  const n = messages ? messages.length : 0
  if (n <= size + slack) return { start: 0, firstId: null }
  if (firstId != null) {
    for (let i = 0; i < n; i++) if (messages[i].id === firstId) return { start: i, firstId }
  }
  const start = n - size
  return { start, firstId: messages[start]?.id ?? null }
}

/** Nueva ancla al pulsar «mostrar más»: retrocede `step` mensajes desde `start` (null = todo visible). */
export function expandAnchor(messages, start, step = WINDOW_STEP) {
  const s = Math.max(0, start - step)
  return s === 0 ? null : (messages[s]?.id ?? null)
}

/** Mapa id → índice en O(n) (una sola vez por cambio de la lista) para quien necesite posiciones sin findIndex por mensaje. */
export function indexById(messages) {
  const m = new Map()
  for (let i = 0; i < (messages ? messages.length : 0); i++) m.set(messages[i].id, i)
  return m
}
