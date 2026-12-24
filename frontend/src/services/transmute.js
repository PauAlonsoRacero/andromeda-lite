/**
 * transmute.js — cambio de tema fluido (1.4).
 * (La mezcla en sí la hace CSS: variables registradas con @property, ver liquid.css.)
 * Antes usaba View Transitions, pero esa API congela la página en imágenes planas: durante la transición el
 * `backdrop-filter` (el blur del cristal) desaparecía. Ahora el DOM sigue vivo y solo se activa, durante un instante,
 * una clase que anima colores/bordes/sombras; el blur nunca se interrumpe. Con «reducir movimiento»: cambio instantáneo.
 */
export const DURATION_MS = 860
// Duración de la mezcla en CSS (liquid.css / ui12.css: .78 s): `transmuting` no se quita antes
export const MIN_MS = 780
let _timer = 0
let _safety = 0
let _turn = 0

export function rememberPointer() { /* conservado por compatibilidad: ya no hay círculo que crezca */ }

/** Radio (en px) necesario para cubrir la pantalla desde el origen. Puro y probado. */
export function coverRadius(ox, oy, w, h) {
  return Math.hypot(Math.max(ox * w, w - ox * w), Math.max(oy * h, h - oy * h))
}

export function canTransmute(doc = globalThis.document, win = globalThis.window) {
  if (!doc?.documentElement) return false
  try { if (win?.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return false } catch { /* sigue */ }
  return true
}

/** Espera a que acaben TODAS las transiciones CSS en curso (con tope), para no cortarlas a medias: un corte salta al valor final. */
export function settleTransitions(doc = globalThis.document, capMs = 2400) {
  const pend = (doc.getAnimations?.() || []).filter((a) => a.transitionProperty !== undefined && a.playState === 'running')
  if (!pend.length) return Promise.resolve()
  return new Promise((res) => {
    const done = () => res()
    const cap = setTimeout(done, capMs)
    Promise.allSettled(pend.map((a) => a.finished)).then(() => { clearTimeout(cap); done() })
  })
}

export function transmute(apply) {
  if (!canTransmute()) { apply(); return Promise.resolve() }
  const root = document.documentElement
  root.classList.add('transmuting')
  apply()
  // VIS-08 (medido con tests/e2e/transmute_flow.py): antes, la red de seguridad de una transmutación ANTERIOR seguía viva
  // (su setTimeout no se cancelaba) y quitaba `transmuting` a mitad de la siguiente: las variables saltaban al valor final
  // (la barra lateral a los ~350 ms al salir de incógnito). Ahora cada llamada tiene su turno: solo la última puede terminar,
  // y sus dos temporizadores se cancelan al empezar otra.
  const turno = ++_turn
  clearTimeout(_timer); clearTimeout(_safety)
  const t0 = performance.now()
  return new Promise((res) => {
    const end = () => {
      if (turno === _turn) { clearTimeout(_timer); clearTimeout(_safety); root.classList.remove('transmuting') }
      res()
    }
    // Una transición sustituida resuelve su `finished` antes de tiempo: se espera a que no quede ninguna en curso y, como
    // mínimo, la duración de la mezcla.
    const settle = () => settleTransitions(document).then(() => {
      if (turno !== _turn) { res(); return }
      const quedan = (document.getAnimations?.() || []).some((a) => a.transitionProperty !== undefined && a.playState === 'running')
      if (quedan) { settle(); return }
      _timer = setTimeout(end, Math.max(30, MIN_MS - (performance.now() - t0)))
    })
    _safety = setTimeout(end, DURATION_MS * 4)       // red de seguridad (solo la de este turno)
    requestAnimationFrame(() => requestAnimationFrame(settle))
  })
}

/** ¿Hay un cambio estético real entre dos claves? La primera pintura (prev === null) no se anima. Puro y probado. */
export const changedKey = (prev, next) => prev !== null && prev !== next
