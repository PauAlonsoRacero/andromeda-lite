/**
 * boardmodel.js — Pizarra: geometría y colores (sin DOM). Lo mismo que calcula el servidor al exportar
 * (environments/board_layout.py y kinds/board.py): lo que se ve aquí es lo que sale en el archivo.
 */
const HEX = /^#[0-9a-fA-F]{6}$/
const TOL = 3

export const center = (n) => [n.x + n.w / 2, n.y + n.h / 2]

/** Punto del borde de la caja de `n` en la dirección de (tx, ty): las flechas llegan al borde, no al centro. */
export function edgePoint(n, tx, ty) {
  const [cx, cy] = center(n)
  const dx = tx - cx, dy = ty - cy
  if (!dx && !dy) return [cx, cy]
  const s = Math.min((n.w / 2) / Math.abs(dx || 1e-9), (n.h / 2) / Math.abs(dy || 1e-9))
  return [cx + dx * s, cy + dy * s]
}

const onEdge = ([x, y], n) => {
  const inside = x >= n.x - TOL && x <= n.x + n.w + TOL && y >= n.y - TOL && y <= n.y + n.h + TOL
  const deep = x > n.x + TOL && x < n.x + n.w - TOL && y > n.y + TOL && y < n.y + n.h - TOL
  return inside && !deep
}

/** Recorrido de un conector: el trazado guardado mientras toque sus dos notas; si una se ha movido, la línea recta. */
export function route(e, a, b) {
  const p = e.points
  if (Array.isArray(p) && p.length >= 2 && onEdge(p[0], a) && onEdge(p.at(-1), b)) return p
  const [ax, ay] = center(a), [bx, by] = center(b)
  return [edgePoint(a, bx, by), edgePoint(b, ax, ay)]
}

/** Centro del tramo más largo: ahí va el rótulo. */
export function middle(points) {
  let best = 0, at = points[0]
  for (let i = 1; i < points.length; i++) {
    const [a, b] = [points[i - 1], points[i]], d = Math.hypot(b[0] - a[0], b[1] - a[1])
    if (d > best) { best = d; at = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2] }
  }
  return at
}

const rgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16))
const lum = (h) => { const [r, g, b] = rgb(h).map((v) => { const c = v / 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4 }); return 0.2126 * r + 0.7152 * g + 0.0722 * b }
export const contrast = (a, b) => { const [x, y] = [lum(a), lum(b)]; return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05) }

/** Colores del tema de la pizarra; null si no lleva uno (entonces manda el aspecto de la aplicación). */
export function skin(theme) {
  if (!theme || !HEX.test(theme.background || '') || !HEX.test(theme.text || '')) return null
  return { background: theme.background, text: theme.text, line: HEX.test(theme.muted || '') ? theme.muted : theme.text, dark: lum(theme.background) < 0.18 }
}
/** Tinta legible sobre un relleno: la del tema si se lee, y si no blanco o negro. */
export function inkOn(fill, k) {
  if (!HEX.test(fill || '')) return k ? k.text : ''
  if (k && contrast(k.text, fill) >= 4.5) return k.text
  return contrast('#ffffff', fill) > contrast('#1d1d1f', fill) ? '#ffffff' : '#1d1d1f'
}
