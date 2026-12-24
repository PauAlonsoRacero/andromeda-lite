/**
 * coalesce.js — PERF-ARCH 2: agrupa ráfagas de guardados en uno solo (el último valor gana).
 * `saveConversations` serializa y envía TODAS las conversaciones (hasta 12 MB) en cada cambio; un turno de chat dispara 2-3 seguidos
 * (mensaje del usuario, hueco de la respuesta, respuesta final). Con una espera corta solo se escribe el último estado.
 * `flush()` fuerza el guardado pendiente (al ocultar o cerrar la ventana: no se pierde nada). Puro y probado con node --test.
 */
export function makeCoalescer(fn, delayMs = 250, { setT = setTimeout, clearT = clearTimeout } = {}) {
  let timer = null, has = false, pending
  const run = () => { timer = null; if (!has) return; const v = pending; has = false; pending = undefined; fn(v) }
  return {
    push(v) { pending = v; has = true; if (timer === null) timer = setT(run, delayMs) },
    flush() { if (timer !== null) { clearT(timer); timer = null } run() },
    pending: () => has,
  }
}

/**
 * Debounce POR CLAVE (3-dic, hallazgo 10): un slider que dispara `input` decenas de veces por segundo hacía un PUT a /api/uistate
 * por evento (reescritura completa + fsync). Aquí, por cada clave, solo se envía el último valor tras `delayMs` sin cambios.
 * `flushAll()` envía lo pendiente (al ocultar o cerrar la ventana).
 */
export function makeKeyedDebounce(fn, delayMs = 300, { setT = setTimeout, clearT = clearTimeout } = {}) {
  const pend = new Map()          // clave → { timer, value }
  const fire = (key) => { const p = pend.get(key); if (!p) return; pend.delete(key); fn(key, p.value) }
  return {
    push(key, value) {
      const p = pend.get(key)
      if (p) clearT(p.timer)
      pend.set(key, { value, timer: setT(() => fire(key), delayMs) })
    },
    flushAll() { for (const [key, p] of [...pend]) { clearT(p.timer); fire(key) } },
    pending: () => pend.size,
  }
}
