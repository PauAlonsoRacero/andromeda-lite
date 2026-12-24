/**
 * designmodel.js — Diseño tipo lienzo (Canva): lógica pura de capas (sin DOM). Las capas siguen el esquema de
 * backend/app/artifacts/kinds/design_layers.py; el SVG final lo genera SIEMPRE el servidor a partir de ellas.
 * Aquí: capas nuevas, límites, operaciones de parche y la geometría de arrastrar/redimensionar.
 */

export const TOOLS = ['text', 'rect', 'ellipse', 'line', 'image']
export const SIZES = { post: [1080, 1080], historia: [1080, 1920], a4: [794, 1123], presentacion: [1920, 1080] }
export const FONTS = ['sans', 'serif', 'mono']
export const FONT_CSS = { sans: 'Helvetica, Arial, sans-serif', serif: "Georgia, 'Times New Roman', serif", mono: 'Menlo, Consolas, monospace' }
export const MAX_LAYERS = 300
export const MAX_IMAGE_B64 = 2_000_000
const NUM = { x: [-10000, 10000], y: [-10000, 10000], w: [0, 10000], h: [0, 10000], rotation: [-360, 360], strokeWidth: [0, 200],
  radius: [0, 2000], opacity: [0, 1], fontSize: [4, 500] }

export const isColor = (v) => v === 'none' || /^#[0-9a-fA-F]{6}$/.test(String(v || ''))
export const imageOk = (src) => /^data:image\/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/=]+$/.test(String(src || '')) && String(src).length <= MAX_IMAGE_B64

/** Acota un número al rango del esquema (y redondea lo que son píxeles). */
export function clampNum(key, v) {
  const [lo, hi] = NUM[key] || [-Infinity, Infinity]
  let n = Number(v)
  if (!Number.isFinite(n)) n = lo > 0 ? lo : 0
  n = Math.min(hi, Math.max(lo, n))
  return key === 'opacity' ? Math.round(n * 100) / 100 : Math.round(n)
}

/** Id libre del tipo `<tipo>-<n>` dentro de las capas. */
export function freeId(layers, type) {
  const used = new Set((layers || []).map((l) => l.id))
  let n = 1
  while (used.has(`${type}-${n}`)) n++
  return `${type}-${n}`
}

/** Capa nueva centrada en el artboard. `src`: la imagen (data URL) o el nombre del icono. */
export function newLayer(type, board, src) {
  const W = board.width, H = board.height, m = Math.min(W, H)
  const id = freeId(board.layers, type)
  const box = (w, h) => ({ x: Math.round((W - w) / 2), y: Math.round((H - h) / 2), w: Math.round(w), h: Math.round(h) })
  switch (type) {
    case 'text': return { id, type, name: 'Texto', ...box(W * 0.7, m * 0.1), text: 'Escribe aquí', fontSize: Math.max(16, Math.round(m * 0.06)), color: '#111111', align: 'center', font: 'sans', fontWeight: 'normal' }
    case 'ellipse': return { id, type, name: 'Círculo', ...box(m * 0.3, m * 0.3), fill: '#f08c5f', stroke: 'none', strokeWidth: 0 }
    case 'line': return { id, type, name: 'Línea', ...box(W * 0.5, 0), stroke: '#111111', strokeWidth: Math.max(2, Math.round(m * 0.006)) }
    case 'badge': return { id, type, name: 'Etiqueta', ...box(m * 0.26, m * 0.07), text: 'Nuevo', fontSize: Math.max(12, Math.round(m * 0.032)), fill: '#3b5bdb', color: '#ffffff' }
    case 'icon': return { id, type, name: 'Icono', ...box(m * 0.18, m * 0.18), icon: src, color: '#111111' }
    case 'image': return { id, type, name: 'Imagen', ...box(m * 0.5, m * 0.5), src }
    default: return { id, type: 'rect', name: 'Rectángulo', ...box(m * 0.4, m * 0.25), fill: '#3b5bdb', stroke: 'none', strokeWidth: 0, radius: Math.round(m * 0.02) }
  }
}

// ── operaciones de parche (el servidor regenera /artboards/i/source) ─────────────────────────────────────────────────
const lp = (b, j) => `/artboards/${b}/layers/${j}`

export function opAddLayer(board, b, layer) {
  if ((board.layers || []).length >= MAX_LAYERS) return null
  return { op: 'add', path: `${lp(b, (board.layers || []).length)}`, value: layer }
}

/** Cambios de propiedades de una capa → `add` por campo (crea o sustituye). Valores fuera de esquema se descartan/acotan. */
export function opsProps(b, j, changes) {
  const out = []
  for (const [k, v] of Object.entries(changes || {})) {
    if (k in NUM) out.push({ op: 'add', path: `${lp(b, j)}/${k}`, value: clampNum(k, v) })
    else if (['fill', 'stroke', 'color'].includes(k)) { if (isColor(v)) out.push({ op: 'add', path: `${lp(b, j)}/${k}`, value: v }) }
    else if (k === 'text') out.push({ op: 'add', path: `${lp(b, j)}/text`, value: String(v ?? '').slice(0, 5000) })
    else if (k === 'name') out.push({ op: 'add', path: `${lp(b, j)}/name`, value: String(v ?? '').slice(0, 60) })
    else if (k === 'fontWeight' && ['normal', 'bold'].includes(v)) out.push({ op: 'add', path: `${lp(b, j)}/fontWeight`, value: v })
    else if (k === 'align' && ['left', 'center', 'right'].includes(v)) out.push({ op: 'add', path: `${lp(b, j)}/align`, value: v })
    else if (k === 'font' && FONTS.includes(v)) out.push({ op: 'add', path: `${lp(b, j)}/font`, value: v })
  }
  return out
}

export const opDeleteLayer = (b, j) => ({ op: 'remove', path: lp(b, j) })

/** Subir (+1, hacia delante) o bajar (−1) una capa en el orden de pintado. */
export function opsReorder(board, b, j, dir) {
  const n = (board.layers || []).length, k = j + dir
  if (k < 0 || k >= n) return []
  return [opDeleteLayer(b, j), { op: 'add', path: lp(b, k), value: board.layers[j] }]
}

export function opDuplicateLayer(board, b, j) {
  const l = board.layers?.[j]
  if (!l || (board.layers || []).length >= MAX_LAYERS) return null
  return { op: 'add', path: lp(b, j + 1), value: { ...l, id: freeId(board.layers, l.type), x: clampNum('x', l.x + 24), y: clampNum('y', l.y + 24) } }
}

export const opBackground = (b, color) => (isColor(color) ? { op: 'add', path: `/artboards/${b}/background`, value: color } : null)

// ── geometría ─────────────────────────────────────────────────────────────────────────────────────────────────────────
/** Mover: desplazamiento en píxeles de pantalla → coordenadas del artboard según la escala del lienzo. */
export function moved(layer, dxScreen, dyScreen, scale) {
  const s = scale > 0 ? scale : 1
  return { x: clampNum('x', layer.x + dxScreen / s), y: clampNum('y', layer.y + dyScreen / s) }
}

/** Redimensionar desde la esquina inferior derecha (mínimo 1 px; una línea puede tener alto 0). */
export function resized(layer, dxScreen, dyScreen, scale) {
  const s = scale > 0 ? scale : 1
  const minH = layer.type === 'line' ? 0 : 1
  return { w: clampNum('w', Math.max(1, layer.w + dxScreen / s)), h: clampNum('h', Math.max(minH, layer.h + dyScreen / s)) }
}

/** Escala para que el artboard quepa en el hueco disponible (nunca amplía por encima de 1). */
export function fitScale(boardW, boardH, availW, availH) {
  if (!boardW || !boardH || !availW || !availH) return 1
  return Math.min(1, availW / boardW, availH / boardH)
}

/** Ancla de texto SVG según la alineación (igual que el servidor). */
export const textAnchor = (align) => ({ left: 'start', center: 'middle', right: 'end' }[align || 'left'])
export const textX = (l) => (l.align === 'center' ? l.x + l.w / 2 : l.align === 'right' ? l.x + l.w : l.x)

// ── Lote UI-C: herramientas de la barra flotante (seleccionar, mano, nota, lápiz) y cuadrícula ─────────────────────────
/** Herramientas de la píldora del lienzo (las de forma crean capas; select/hand solo cambian el modo del puntero). */
export const CANVAS_TOOLS = ['select', 'hand', 'text', 'note', 'pencil', 'rect', 'ellipse', 'line', 'image']
export const GRID = 24
export const MAX_POINTS = 1000

/** Ajuste a la cuadrícula (si está activa). */
export const snap = (v, on, g = GRID) => (on ? Math.round(v / g) * g : Math.round(v))

/** Nota adhesiva = rectángulo amarillo + texto encima (dos capas con ids libres). */
export function noteLayers(board) {
  const W = board.width, H = board.height, m = Math.min(W, H), s = Math.round(m * 0.28)
  const x = Math.round((W - s) / 2), y = Math.round((H - s) / 2)
  const rect = { id: freeId(board.layers, 'note'), type: 'rect', name: 'Nota', x, y, w: s, h: s, fill: '#fff3bf', stroke: 'none', strokeWidth: 0, radius: Math.round(s * 0.04) }
  const pad = Math.round(s * 0.08)
  const text = { id: freeId([...(board.layers || []), rect], 'text'), type: 'text', name: 'Nota', x: x + pad, y: y + pad, w: s - 2 * pad, h: Math.round(s * 0.3),
    text: 'Nota', fontSize: Math.max(14, Math.round(s * 0.1)), color: '#5c4400', align: 'left', font: 'sans', fontWeight: 'normal' }
  return [rect, text]
}

/** Reduce una lista de puntos [[x,y]…] a como mucho `max` puntos conservando el primero y el último. */
export function thin(points, max = MAX_POINTS / 2) {
  const p = points || []
  if (p.length <= max) return p.slice()
  const step = (p.length - 1) / (max - 1)
  return Array.from({ length: max }, (_, i) => p[Math.round(i * step)])
}

/** Trazo de lápiz (puntos absolutos del artboard) → capa «path» con los puntos normalizados 0..1000 en su caja. null si es un clic. */
export function pencilLayer(board, points, stroke = '#111111', strokeWidth = 4) {
  const p = thin((points || []).filter((q) => Number.isFinite(q?.[0]) && Number.isFinite(q?.[1])))
  if (p.length < 2) return null
  const xs = p.map((q) => q[0]), ys = p.map((q) => q[1])
  const x = Math.min(...xs), y = Math.min(...ys), w = Math.max(1, Math.max(...xs) - x), h = Math.max(1, Math.max(...ys) - y)
  const norm = p.flatMap(([a, b]) => [Math.round(((a - x) / w) * 1000), Math.round(((b - y) / h) * 1000)])
  return { id: freeId(board.layers, 'path'), type: 'path', name: 'Trazo', x: clampNum('x', x), y: clampNum('y', y), w: clampNum('w', w), h: clampNum('h', h),
    stroke: isColor(stroke) && stroke !== 'none' ? stroke : '#111111', strokeWidth: clampNum('strokeWidth', strokeWidth), points: norm }
}

/** Puntos absolutos de una capa «path» (igual que el servidor) en formato del atributo SVG `points`. */
export function pathPointsAttr(l) {
  const p = l.points || []
  const out = []
  for (let i = 0; i + 1 < p.length; i += 2) out.push(`${+(l.x + (p[i] / 1000) * l.w).toFixed(1)},${+(l.y + (p[i + 1] / 1000) * l.h).toFixed(1)}`)
  return out.join(' ')
}

/** Capas dibujables, igual que `primitives` del servidor: una etiqueta es su fondo y su texto; un icono, sus trazos. */
export function primitives(l, icons = {}) {
  const base = Object.fromEntries(['x', 'y', 'w', 'h', 'rotation', 'opacity'].filter((k) => k in l).map((k) => [k, l[k]]))
  if (l.type === 'badge') {
    const size = l.fontSize || 24, h = size * 1.25
    return [{ ...base, id: l.id, type: 'rect', fill: l.fill || '#3b5bdb', stroke: l.stroke || 'none', strokeWidth: l.strokeWidth || 0, radius: Math.min(l.radius ?? l.h / 2, l.h / 2, l.w / 2) },
      { ...base, id: l.id, type: 'text', y: l.y + (l.h - h) / 2, h, text: l.text || '', fontSize: size, align: 'center', color: l.color || '#ffffff', font: l.font || 'sans', fontWeight: l.fontWeight || 'bold' }]
  }
  if (l.type === 'icon') {
    const stroke = l.stroke && l.stroke !== 'none' ? l.stroke : l.color || '#111111'
    return (icons[l.icon] || []).map((points) => ({ ...base, id: l.id, type: 'path', points, closed: points[0] === points.at(-2) && points[1] === points.at(-1), stroke, fill: l.fill || 'none', strokeWidth: l.strokeWidth || Math.max(2, Math.min(l.w, l.h) * 0.07) }))
  }
  return [l]
}

/** Posición en el artboard a partir de un punto de pantalla, el rectángulo del SVG y la escala. */
export const toBoard = (clientX, clientY, rect, scale) => [(clientX - rect.left) / (scale || 1), (clientY - rect.top) / (scale || 1)]
