/**
 * rewriteText.js — cambia el texto de un cuadro a la vista: los píxeles se llevan el original y el nuevo surge de la nada, de arriba
 * abajo, palabra a palabra. `apply()` escribe el texto nuevo y devuelve false si ya no procede (la persona cambió de chat o de texto).
 * → true si se cambió.
 */
import { pixelWipe, still } from './pixelWipe.js'

const COPIED = ['font', 'letterSpacing', 'wordSpacing', 'textAlign', 'textIndent', 'textTransform', 'fontFeatureSettings', 'fontKerning', 'tabSize',
  'direction', 'paddingTop', 'paddingRight', 'paddingBottom', 'paddingLeft', 'color']
const TRAVEL = 900                      // ms que tarda la aparición en bajar hasta la última línea
const BLOOM = 720                       // ms que tarda cada palabra en formarse

/** Retardo de una palabra: manda la altura; dentro de la línea, un leve avance hacia la derecha. x, y: 0–1. */
export const wordDelay = (x, y, lines) => (y + x * .8 / Math.max(1, lines)) * TRAVEL * Math.min(1, .35 + lines * .13)

/** Doble del cuadro con cada palabra suelta. null si no parte las líneas igual que el original: entonces no se usa. */
function twin(el, host) {
  const style = getComputedStyle(el), box = el.getBoundingClientRect(), origin = host.getBoundingClientRect()
  const copy = document.createElement('div')
  copy.className = 'text-twin'
  copy.setAttribute('aria-hidden', 'true')
  for (const name of COPIED) copy.style[name] = style[name]
  Object.assign(copy.style, { left: box.left - origin.left - host.clientLeft + 'px', top: box.top - origin.top - host.clientTop + 'px',
    width: el.clientWidth + 'px', height: el.clientHeight + 'px' })
  const words = []
  for (const part of el.value.split(/(\s+)/)) {
    if (!part) continue
    if (/^\s/.test(part)) { copy.append(part); continue }
    const word = document.createElement('span')
    word.textContent = part
    copy.append(word); words.push(word)
  }
  host.append(copy)
  if (Math.abs(copy.scrollHeight - el.scrollHeight) > 3) { copy.remove(); return null }
  return { copy, words }
}

/** El texto ya escrito en `el` se forma de arriba abajo. */
async function conjure(el, host) {
  el.scrollTop = 0
  const made = twin(el, host)
  if (!made) return void await el.animate?.([{ opacity: 0 }, { opacity: 1 }], { duration: 600, easing: 'ease-out' }).finished.catch(() => {})
  const { copy, words } = made, w = copy.clientWidth || 1, h = copy.clientHeight || 1
  const seen = words.map(word => ({ word, x: word.offsetLeft / w, y: word.offsetTop / h })).filter(item => item.y < 1)
  const lines = new Set(seen.map(item => item.y)).size
  el.style.opacity = '0'
  const { color } = getComputedStyle(copy), glow = 'var(--accent-vivid,var(--blue))'
  try {
    await Promise.all(seen.map(({ word, x, y }) => word.animate([
      { opacity: 0, color: glow, textShadow: `0 0 14px ${glow}`, filter: 'blur(9px)', transform: 'translateY(-7px) scale(1.04)' },
      { opacity: .8, color: glow, textShadow: `0 0 10px ${glow}`, filter: 'blur(2px)', transform: 'translateY(-1px) scale(1.005)', offset: .5 },
      { opacity: 1, color, textShadow: '0 0 0 transparent', filter: 'blur(0)', transform: 'none' },
    ], { duration: BLOOM, delay: wordDelay(x, y, lines), easing: 'cubic-bezier(.22,.7,.2,1)', fill: 'both' }).finished))
  } catch { /* cancelada: el texto real ya está escrito */ } finally {
    el.style.opacity = ''
    copy.remove()
  }
}

export async function rewriteText(el, host, apply) {
  const before = el.offsetHeight
  const out = await pixelWipe(el, { host, key: 'out', mode: 'out', duration: 760 })
  if (!el.isConnected || apply() === false) return false
  if (!out || still()) return true
  const after = el.offsetHeight
  if (after !== before) {
    // El cuadro crece vacío y después se forma el texto: con los dos a la vez las líneas bailarían.
    el.style.opacity = '0'
    await el.animate?.([{ height: before + 'px' }, { height: after + 'px' }], { duration: 260, easing: 'cubic-bezier(.22,.8,.24,1)' }).finished.catch(() => {})
    el.style.opacity = ''
  }
  await conjure(el, host)
  return true
}
