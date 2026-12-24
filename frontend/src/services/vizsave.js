/** vizsave.js — guardar lo que sale de un gráfico o animación. En la app de escritorio escribe el backend en Descargas; en el navegador, descarga normal. */
import { isDesktopApp, saveBlobFile, saveTextFile } from './download.js'
import { imageFileName } from './exportimage.js'

export async function vizPost(path, body) {
  const r = await fetch(`/api/viz/${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  if (r.ok) return r
  const d = await r.json().catch(() => ({}))
  throw new Error(typeof d.detail === 'string' ? d.detail : d.error || `HTTP ${r.status}`)
}
const name = (title, ext) => imageFileName(title || 'grafico').replace(/\.png$/, '.' + ext)

export async function toBase64(bytes) {
  let s = ''
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  return btoa(s)
}

/** PowerPoint, Excel, Word, CSV o cuaderno: los genera el backend. */
export async function saveExport(spec, format, { masked = false, png = null } = {}) {
  const r = await vizPost('export', { spec, format, masked, png, save: isDesktopApp() })
  if (!isDesktopApp()) await saveBlobFile(name(spec.title, format), await r.blob())
}
export async function savePng(bytes, title) {
  if (isDesktopApp()) await vizPost('image', { title, png: await toBase64(bytes) })
  else await saveBlobFile(name(title, 'png'), new Blob([bytes], { type: 'image/png' }))
}
export async function saveSvg(svg, title) {
  const r = await saveTextFile(name(title, 'svg'), svg, 'image/svg+xml')
  if (!r.ok) throw new Error(r.error)
}

// ── SVG suelto: se fijan los colores del tema, porque fuera de la app no hay hojas de estilo ──
/** Fondo liso y neutro: el de la ventana es un degradado del tema y no encaja en un documento. */
export const exportBackground = () => (document.body.classList.contains('theme-light') ? '#ffffff' : '#1c1c1e')
const PROPS = ['fill', 'stroke', 'stroke-width', 'stroke-dasharray', 'stroke-linejoin', 'stroke-linecap', 'opacity', 'fill-opacity', 'font-size', 'font-weight', 'paint-order']
export function chartSvg(el, title) {
  const src = el.querySelector('svg.chart-svg'), dst = src.cloneNode(true)
  const a = [src, ...src.querySelectorAll('*')], b = [dst, ...dst.querySelectorAll('*')]
  a.forEach((n, i) => {
    const cs = getComputedStyle(n)
    for (const p of PROPS) { const v = cs.getPropertyValue(p); if (v) b[i].setAttribute(p, v) }
    for (const at of ['class', 'tabindex', 'aria-hidden', 'focusable']) b[i].removeAttribute(at)
  })
  const [x, y, w, h] = src.getAttribute('viewBox').split(/\s+/).map(Number), top = title ? 28 : 0
  dst.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
  dst.setAttribute('viewBox', `${x} ${y - top} ${w} ${h + top}`); dst.setAttribute('width', w); dst.setAttribute('height', h + top)
  dst.setAttribute('font-family', 'system-ui, sans-serif')
  const cs = getComputedStyle(el), ns = 'http://www.w3.org/2000/svg'
  const bg = document.createElementNS(ns, 'rect')
  for (const [k, v] of Object.entries({ x, y: y - top, width: w, height: h + top, fill: exportBackground() })) bg.setAttribute(k, v)
  dst.prepend(bg)
  if (title) {
    const tx = document.createElementNS(ns, 'text')
    for (const [k, v] of Object.entries({ x: x + 12, y: y - 9, fill: cs.color, 'font-size': 14, 'font-weight': 600 })) tx.setAttribute(k, v)
    tx.textContent = title
    dst.append(tx)
  }
  return new XMLSerializer().serializeToString(dst)
}
export async function svgToPng(svg, scale = 2) {
  const img = new Image()
  await new Promise((ok, ko) => { img.onload = ok; img.onerror = () => ko(new Error('SVG')); img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg) })
  const c = document.createElement('canvas')
  c.width = img.width * scale; c.height = img.height * scale
  c.getContext('2d').drawImage(img, 0, 0, c.width, c.height)
  const blob = await new Promise((ok, ko) => c.toBlob(b => (b ? ok(b) : ko(new Error('PNG'))), 'image/png'))
  return new Uint8Array(await blob.arrayBuffer())
}
