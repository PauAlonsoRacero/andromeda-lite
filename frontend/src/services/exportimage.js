import { exportScale } from './display.js'
/**
 * exportimage.js — «Copiar como imagen» de un widget (1.3).
 * Clona el nodo, fija los estilos calculados de cada elemento (así las variables CSS del tema quedan resueltas),
 * lo dibuja como SVG <foreignObject> en un canvas ×2 y saca un PNG. Sin dependencias y sin red.
 * Límite honesto: probado en Chromium; WebView2/WKWebView sin verificar. Si el portapapeles de imágenes no está
 * disponible, el llamador descarga el PNG.
 */
const SKIP = new Set(['SCRIPT', 'STYLE'])

function inlineStyles(src, dst) {
  const cs = getComputedStyle(src)
  let css = ''
  for (let i = 0; i < cs.length; i++) css += `${cs[i]}:${cs.getPropertyValue(cs[i])};`
  dst.setAttribute('style', css)
  const sc = src.children, dc = dst.children
  for (let i = 0; i < sc.length; i++) if (!SKIP.has(sc[i].tagName)) inlineStyles(sc[i], dc[i])
}

/** Pequeño ayudante puro (probado en node): nombre de archivo seguro a partir del título. */
export function imageFileName(title, now = new Date()) {
  const slug = String(title || 'widget').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '')
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 40) || 'widget'
  const d = now.toISOString().slice(0, 10)
  return `andromeda-${slug}-${d}.png`
}

export async function elementToPng(el, scale = exportScale(globalThis.devicePixelRatio)) {
  const r = el.getBoundingClientRect()
  const w = Math.ceil(r.width), h = Math.ceil(r.height)
  const clone = el.cloneNode(true)
  inlineStyles(el, clone)
  clone.querySelectorAll('[data-no-export]').forEach(n => n.remove())
  clone.setAttribute('xmlns', 'http://www.w3.org/1999/xhtml')
  const bg = getComputedStyle(document.body).backgroundColor
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}"><foreignObject width="100%" height="100%">` +
    `<div xmlns="http://www.w3.org/1999/xhtml" style="width:${w}px;height:${h}px;background:${bg}">${new XMLSerializer().serializeToString(clone)}</div></foreignObject></svg>`
  const img = new Image()
  img.decoding = 'sync'
  await new Promise((ok, ko) => { img.onload = ok; img.onerror = () => ko(new Error('No se pudo dibujar el widget')); img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg) })
  const canvas = document.createElement('canvas')
  canvas.width = w * scale; canvas.height = h * scale
  const ctx = canvas.getContext('2d')
  ctx.scale(scale, scale)
  ctx.drawImage(img, 0, 0)
  return await new Promise((ok, ko) => canvas.toBlob(b => (b ? ok(b) : ko(new Error('PNG vacío'))), 'image/png'))
}

/** Copia al portapapeles; si no se puede, descarga. Devuelve 'copied' | 'downloaded'. */
export async function copyElementAsImage(el, title) {
  const blob = await elementToPng(el)
  try {
    if (navigator.clipboard?.write && globalThis.ClipboardItem) {
      await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })])
      return 'copied'
    }
  } catch { /* cae a la descarga */ }
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = imageFileName(title)
  document.body.appendChild(a); a.click(); a.remove()
  setTimeout(() => URL.revokeObjectURL(a.href), 4000)
  return 'downloaded'
}
