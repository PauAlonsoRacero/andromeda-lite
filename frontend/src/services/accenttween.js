/**
 * accenttween.js — el color de acento no se puede registrar con @property (los var(--accent, #hex) de reserva dependen de que no exista),
 * así que en la transmutación se interpola a mano entre el acento anterior y el nuevo. Funciones puras + un bucle de fotogramas.
 */
export function parseHex(h) {
  const s = String(h || '').replace('#', '')
  if (!/^[0-9a-f]{6}$/i.test(s)) return null
  const n = parseInt(s, 16)
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255]
}
export const toHex = (rgb) => '#' + rgb.map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, '0')).join('')
export function lerpHex(a, b, t) {
  const A = parseHex(a), B = parseHex(b)
  if (!A || !B) return t >= 1 ? b : a
  return toHex(A.map((v, i) => v + (B[i] - v) * t))
}
/** Curva suave (misma que la de la transmutación, aproximada): arranque y llegada suaves. */
export const easeInOut = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2)

let _raf = 0
/** Anima de `from` a `to` en `ms`; `set(hex)` se llama en cada fotograma y con el valor final exacto al terminar. */
export function tweenAccent(from, to, ms, set, raf = globalThis.requestAnimationFrame, now = () => globalThis.performance.now()) {
  if (_raf && globalThis.cancelAnimationFrame) globalThis.cancelAnimationFrame(_raf)
  if (!parseHex(from) || !parseHex(to) || from === to || !raf) { set(to); return }
  const t0 = now()
  const step = () => {
    const k = Math.min(1, (now() - t0) / ms)
    if (k >= 1) { _raf = 0; set(to); return }
    set(lerpHex(from, to, easeInOut(k)))
    _raf = raf(step)
  }
  _raf = raf(step)
}
