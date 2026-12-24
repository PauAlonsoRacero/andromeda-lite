/**
 * pixelWipe.js — barrido de píxeles reutilizable: un frente de bloques de color cruza el elemento en diagonal y, detrás de él,
 * el contenido aparece (`mode: 'in'`) o desaparece (`mode: 'out'`).
 *
 *   await pixelWipe(el, { host, key, mode, duration })
 *
 * El elemento no se copia ni se captura: se recorta con una máscara que sigue al frente y los bloques van en un lienzo que se añade a
 * `host` (posicionado) y se retira al acabar. Con animaciones apagadas, movimiento reducido o la ventana oculta resuelve al momento.
 * El color sale de `--pixel-wipe` y de él se deriva la rampa. Una sola función para la tarjeta de archivo, el mejorador y lo que venga.
 * Dibuja pixelShader.js (WebGL2); si el equipo no puede, bloques lisos con la misma geometría y los mismos colores.
 */
import { paintWipe, wipeRamp } from './pixelShader.js'

export const ANGLE = 72                 // grados CSS: hacia la derecha y un poco hacia arriba
const JITTER = .42                      // cuánto se adelanta o retrasa cada píxel: poco, para que el frente sea limpio
const BAND = .44                        // ancho del frente respecto al recorrido

export const still = () => document.hidden || document.body.classList.contains('no-anim') ||
  matchMedia('(prefers-reduced-motion: reduce)').matches

const seedOf = (key) => { let seed = 0; for (const c of String(key)) seed = Math.imul(seed ^ c.charCodeAt(0), 16777619); return seed }

/** Ruido estable por clave: el mismo elemento se dibuja siempre igual. */
export function noise(key, n) {
  let seed = seedOf(key)
  return Float32Array.from({ length: n }, () => {
    seed = (seed + 0x6D2B79F5) | 0
    let x = Math.imul(seed ^ seed >>> 15, 1 | seed)
    x ^= x + Math.imul(x ^ x >>> 7, 61 | x)
    return ((x ^ x >>> 14) >>> 0) / 4294967296
  })
}

/** Posición 0–1 de un punto en la línea de un `linear-gradient(ANGLE)` del mismo tamaño: máscara y bloques comparten geometría. */
export function along(x, y, w, h, angle = ANGLE) {
  const a = angle * Math.PI / 180, s = Math.sin(a), c = Math.cos(a)
  return ((x - w / 2) * s - (y - h / 2) * c) / (Math.abs(w * s) + Math.abs(h * c)) + .5
}

/** Frente en el instante t (0–1): empieza sin bloques a la vista y termina con todos fuera. */
export const frontAt = (t) => { const e = .5 - Math.cos(Math.PI * t) / 2; return -BAND * .4 + e * (1 + BAND * 1.8) }

/** Opacidad de un bloque en la posición p con ruido n. 0 = aún no ha llegado el frente o ya pasó. */
export function cellAlpha(front, p, n) {
  const d = (front - p) / BAND - (n - .5) * JITTER
  if (d <= 0 || d >= 1) return 0
  const a = Math.min(1, d / .22, (1 - d) / .3)
  return Math.round(a * (n > .86 ? .55 : 1) * 5) / 5          // escalones, no fundido: se ve como píxeles
}

const PAD = 14                          // margen para que los destellos no se corten en el borde
const MAX_PIXELS = 2.4e6                // un elemento enorme se dibuja a menos resolución antes que perder fotogramas

/** El color ya resuelto de un elemento, en #rrggbb, sea cual sea la notación CSS. */
function hexOf(color) {
  const ctx = Object.assign(document.createElement('canvas'), { width: 1, height: 1 }).getContext('2d')
  ctx.fillStyle = color
  ctx.fillRect(0, 0, 1, 1)
  return '#' + Array.from(ctx.getImageData(0, 0, 1, 1).data.slice(0, 3), v => v.toString(16).padStart(2, '0')).join('')
}

/** Versión sin WebGL: bloques lisos que recorren la misma rampa. */
function flatPainter(ctx, { w, h, pad, scale, cell, key, ramp }) {
  const size = Math.max(cell, Math.sqrt(w * h / 9000)), cols = Math.ceil(w / size), jitter = noise(key, cols * Math.ceil(h / size))
  const place = Float32Array.from(jitter, (_, i) => along((i % cols + .5) * size, (Math.floor(i / cols) + .5) * size, w, h))
  const colors = ramp.map(c => `rgb(${c.map(v => Math.round(v * 255))})`)
  return (front) => {
    ctx.setTransform(scale, 0, 0, scale, pad.left * scale, pad.top * scale)
    ctx.clearRect(-pad.left, -pad.top, w + PAD * 2, h + PAD * 2)
    for (let i = 0; i < place.length; i++) {
      const alpha = cellAlpha(front, place[i], jitter[i])
      if (!alpha) continue
      ctx.globalAlpha = alpha
      ctx.fillStyle = colors[Math.max(0, Math.min(4, Math.floor(((front - place[i]) / BAND - (jitter[i] - .5) * JITTER) * 5)))]
      ctx.fillRect(i % cols * size, Math.floor(i / cols) * size, size, size)
    }
  }
}

export function pixelWipe(el, { host = el.parentElement, key = '', mode = 'in', duration = 1150 } = {}) {
  const box = el.getBoundingClientRect(), w = el.offsetWidth ?? box.width, h = el.offsetHeight ?? box.height   // tamaño sin transformaciones: una escala de entrada no corta el barrido
  const ctx = !still() && host && w > 0 && h > 0 ? document.createElement('canvas').getContext('2d') : null
  if (!ctx) return Promise.resolve(false)
  const canvas = ctx.canvas, origin = host.getBoundingClientRect()
  const left = box.left + (box.width - w) / 2 - origin.left - host.clientLeft + host.scrollLeft
  const top = box.top + (box.height - h) / 2 - origin.top - host.clientTop + host.scrollTop
  // Hacia la derecha y hacia abajo, el margen no puede crear desplazamiento en `host`.
  const room = (free) => Math.max(0, Math.min(PAD, free))
  const pad = { left: PAD, top: PAD, right: room(host.scrollWidth - left - w), bottom: room(host.scrollHeight - top - h) }
  const W = w + pad.left + pad.right, H = h + pad.top + pad.bottom
  const scale = Math.min(devicePixelRatio || 1, 2, Math.sqrt(MAX_PIXELS / (W * H)))
  canvas.className = 'pixel-wipe'
  canvas.setAttribute('aria-hidden', 'true')
  canvas.width = Math.ceil(W * scale); canvas.height = Math.ceil(H * scale)
  Object.assign(canvas.style, { left: left - pad.left + 'px', top: top - pad.top + 'px', width: W + 'px', height: H + 'px' })
  host.append(canvas)
  const light = document.body.classList.contains('theme-light'), turn = ANGLE * Math.PI / 180
  const look = { w, h, pad, scale, key, light, ramp: wipeRamp(hexOf(getComputedStyle(canvas).color), light), band: BAND, seed: seedOf(key),
    
    dir: [Math.sin(turn), -Math.cos(turn)], cell: Math.round(Math.max(4, Math.min(6, Math.sqrt(w * h) / 56))) }
  let flat
  const paint = (front, time) => {
    if (flat || !paintWipe(ctx, { ...look, front, time })) (flat ||= flatPainter(ctx, look))(front)
  }
  const mask = (front) => {
    const at = (front - BAND * .5) * 100, near = `${(at - 9).toFixed(2)}%`, far = `${(at + 9).toFixed(2)}%`
    const image = `linear-gradient(${ANGLE}deg,${mode === 'in' ? `#000 ${near},transparent ${far}` : `transparent ${near},#000 ${far}`})`
    el.style.maskImage = el.style.webkitMaskImage = image
  }
  mask(frontAt(0))
  paint(frontAt(0), 0)                                     // compila aquí: el reloj arranca con todo listo
  return new Promise(resolve => {
    let start
    const finish = (done) => {
      canvas.remove()
      el.style.maskImage = el.style.webkitMaskImage = ''
      resolve(done)
    }
    requestAnimationFrame(function frame(now) {
      start ??= now
      const t = (now - start) / duration
      if (t >= 1) return finish(true)
      if (still() || !el.isConnected || Math.abs((el.offsetWidth ?? el.getBoundingClientRect().width) - w) > 1) return finish(false)
      paint(frontAt(t), t)
      mask(frontAt(t))
      requestAnimationFrame(frame)
    })
  })
}
