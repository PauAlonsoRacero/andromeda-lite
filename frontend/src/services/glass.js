/**
 * glass.js — Luz que sigue al puntero sobre los botones "liquid glass".
 * Una sola escucha delegada en el documento (sin listeners por botón); escribe
 * --mx/--my (%) en el botón bajo el puntero, como máximo una vez por fotograma.
 * Con "reducir movimiento" no hace nada: el botón queda con su brillo fijo.
 */
export const GLASS_SELECTOR = '.btn, .tb-btn, .snd-btn, .sb-nav, .up-btn, .sp-undo, .lang-trigger, .plus-btn, .mic-btn'

/** Posición relativa en % (0–100) del punto dentro de un rectángulo. */
export function relativePoint(x, y, rect) {
  if (!rect || rect.width <= 0 || rect.height <= 0) return { x: 50, y: 50 }
  const cl = (v) => Math.min(100, Math.max(0, v))
  return { x: cl(((x - rect.left) / rect.width) * 100), y: cl(((y - rect.top) / rect.height) * 100) }
}

/** Convierte #rrggbb en color(display-p3 r g b) con los mismos componentes
 *  (más vivo que sRGB, como los colores de sistema de macOS). Null si no es hex. */
export function hexToP3(hex) {
  const m = /^#([0-9a-f]{6})$/i.exec(hex || '')
  if (!m) return null
  const n = parseInt(m[1], 16)
  const f = (v) => (v / 255).toFixed(4)
  return `color(display-p3 ${f((n >> 16) & 255)} ${f((n >> 8) & 255)} ${f(n & 255)})`
}

/** ¿La pantalla y el motor admiten gama ancha (Display P3)? */
export function supportsWideGamut() {
  try {
    return CSS.supports('color', 'color(display-p3 1 1 1)') && matchMedia('(color-gamut: p3)').matches
  } catch { return false }
}

export function initGlassLight() {
  if (typeof document === 'undefined') return () => {}
  if (matchMedia?.('(prefers-reduced-motion: reduce)').matches) return () => {}
  let raf = 0, last = null
  const apply = () => {
    raf = 0
    if (!last) return
    const el = last.target.closest?.(GLASS_SELECTOR)
    if (!el) return
    const p = relativePoint(last.x, last.y, el.getBoundingClientRect())
    el.style.setProperty('--mx', p.x.toFixed(1) + '%')
    el.style.setProperty('--my', p.y.toFixed(1) + '%')
  }
  const move = (e) => { last = { target: e.target, x: e.clientX, y: e.clientY }; if (!raf) raf = requestAnimationFrame(apply) }
  document.addEventListener('pointermove', move, { passive: true })
  return () => { document.removeEventListener('pointermove', move); if (raf) cancelAnimationFrame(raf) }
}
