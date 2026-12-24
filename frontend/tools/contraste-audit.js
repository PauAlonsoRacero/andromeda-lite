/* contraste-audit.js — Auditoría de contraste de botones (WCAG 2.x). Pégalo en la consola del Inspector web (o impórtalo en un test).
   Recorre los botones visibles, calcula el color de texto y el fondo REAL (componiendo los fondos translúcidos de los ancestros) y
   devuelve los que no llegan a 4,5:1 (3:1 si el texto es grande). Los fondos con degradado o imagen se marcan «revisar» (no se calculan).
   Uso:  const fallos = auditContrast();  console.table(fallos);   // [] = todo bien
   No modifica nada de la página. */
function auditContrast(raiz = document, selector = 'button, .btn, [role="button"], a.btn, input[type="button"], input[type="submit"], [class*="-btn"], [class*="btn-"]') {
  const c = document.createElement('canvas'); c.width = c.height = 1
  const ctx = c.getContext('2d', { willReadFrequently: true })
  const rgba = (css) => {                                   // cualquier color CSS (color-mix, display-p3, hsl…) → [r,g,b,a] en sRGB
    ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = '#000'; ctx.fillStyle = css; ctx.fillRect(0, 0, 1, 1)
    const d = ctx.getImageData(0, 0, 1, 1).data
    return [d[0], d[1], d[2], d[3] / 255]                   // getImageData ya devuelve el color sin premultiplicar
  }
  const sobre = (f, b) => { const a = f[3] + b[3] * (1 - f[3]); return a === 0 ? [0, 0, 0, 0] : [0, 1, 2].map(i => (f[i] * f[3] + b[i] * b[3] * (1 - f[3])) / a).concat(a) }
  const lum = ([r, g, b]) => { const f = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4 }; return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b) }
  const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05) }
  const fondo = (el) => {                                   // fondo efectivo: de dentro hacia fuera hasta que sea opaco
    let acc = [0, 0, 0, 0], revisar = false
    for (let e = el; e && e.nodeType === 1; e = e.parentElement) {
      const cs = getComputedStyle(e)
      if (cs.backgroundImage && cs.backgroundImage !== 'none') revisar = true
      acc = sobre(acc, rgba(cs.backgroundColor))
      if (acc[3] >= 0.999) break
    }
    return { color: acc[3] < 0.999 ? sobre(acc, rgba(getComputedStyle(document.body).backgroundColor === 'rgba(0, 0, 0, 0)' ? '#000' : getComputedStyle(document.body).backgroundColor)) : acc, revisar }
  }
  const fallos = []
  for (const el of raiz.querySelectorAll(selector)) {
    const r = el.getBoundingClientRect()
    if (r.width < 4 || r.height < 4) continue
    const cs = getComputedStyle(el)
    if (cs.visibility === 'hidden' || cs.display === 'none' || +cs.opacity === 0) continue
    if (!(el.textContent || '').trim()) continue            // solo botones con texto
    const { color: bg, revisar } = fondo(el)
    const fg = sobre(rgba(cs.color), bg)
    const grande = parseFloat(cs.fontSize) >= 24 || (parseFloat(cs.fontSize) >= 18.66 && +cs.fontWeight >= 700)
    const min = grande ? 3 : 4.5
    const cr = ratio(fg, bg)
    if (cr < min || (revisar && cr < min + 1.5)) {
      fallos.push({ texto: el.textContent.trim().slice(0, 28), clase: String(el.className).slice(0, 40), contraste: +cr.toFixed(2), minimo: min,
        color: cs.color, fondo: `rgb(${bg.slice(0, 3).map(Math.round)})`, nota: revisar ? 'fondo con degradado/imagen: revisar a ojo' : '' })
    }
  }
  return fallos
}
if (typeof module !== 'undefined') module.exports = { auditContrast }
