/**
 * slidemodel.js — Presentación: lógica pura del editor (sin DOM). Genera las operaciones de parche (set/add/remove/move_slide)
 * que el servidor valida contra SLIDE_SPEC; los límites de aquí son los mismos del esquema para no mandar nada que rechace.
 */

export const LAYOUTS = ['title', 'bullets', 'two_columns', 'section', 'quote', 'image', 'table', 'chart', 'kpi', 'timeline', 'cards', 'agenda']
export const LIMITS = { slides: 60, title: 120, subtitle: 200, author: 80, bullets: 8, bullet: 160, column: 6, columnItem: 140, quote: 300, notes: 2000, imageB64: 3_000_000, tableRows: 12, tableCols: 8, cell: 80, chartPoints: 20 }

/** Temas (los mismos de backend/app/artifacts/kinds/slides.py). */
export const THEMES = {
  claro: { primary: '#3B5BDB', background: '#FFFFFF', text: '#1F2937', master: 'claro' },
  oscuro: { primary: '#74C0FC', background: '#111827', text: '#F3F4F6', master: 'oscuro' },
  sobrio: { primary: '#0B7285', background: '#F8F9FA', text: '#212529', master: 'sobrio' },
}

/** Patrón maestro por tema (ART2-014). Mismo reparto que `MASTERS` de backend/app/core/docgen/render.py; sin `master` = «plain» (como antes). */
export const MASTERS = {
  plain: { bar: 'none', footer: false },
  claro: { bar: 'top', footer: true },
  oscuro: { bar: 'left', footer: true },
  sobrio: { bar: 'bottom', footer: true },
}
export const masterOf = (theme) => MASTERS[String(theme?.master || 'plain')] || MASTERS.plain

/** Pie del patrón maestro (igual que `master_footer` del servidor): vacío en portada/sección o si el patrón no lo lleva. */
export function footerText(deckTitle, slide, n, total, theme) {
  if (!masterOf(theme).footer || ['title', 'section'].includes(slide?.layout)) return ''
  return `${String(deckTitle || '').slice(0, 60)} · ${n}/${total}`
}

/** Nombre del tema que coincide con `theme` (o 'personalizado'). */
export function themeName(theme) {
  const t = theme || {}
  const hit = Object.entries(THEMES).find(([, v]) => v.primary.toLowerCase() === String(t.primary || '').toLowerCase()
    && v.background.toLowerCase() === String(t.background || '').toLowerCase())
  return hit ? hit[0] : (theme ? 'personalizado' : 'claro')
}

/** Diapositiva nueva de un layout, con textos de ejemplo que se sustituyen al escribir. */
export function newSlide(layout = 'bullets') {
  switch (layout) {
    case 'title': return { layout, title: 'Título', subtitle: 'Subtítulo' }
    case 'two_columns': return { layout, title: 'Comparación', left: ['Punto A'], right: ['Punto B'] }
    case 'section': return { layout, title: 'Sección' }
    case 'quote': return { layout, title: 'Cita', quote: 'Una frase que resume la idea.' }
    case 'image': return { layout, title: 'Imagen' }
    case 'table': return { layout, title: 'Tabla', table: { header: ['Columna 1', 'Columna 2', 'Columna 3'], rows: [['', '', ''], ['', '', '']] } }
    case 'chart': return { layout, title: 'Gráfico', chart: { kind: 'bar', categories: ['A', 'B', 'C'], series: [{ name: 'Serie 1', values: [3, 5, 2] }] } }
    case 'kpi': return { layout, title: 'Cifras', kpis: [{ value: '0', label: 'Rótulo 1' }, { value: '0', label: 'Rótulo 2' }, { value: '0', label: 'Rótulo 3' }] }
    case 'timeline': return { layout, title: 'Cronología', steps: [{ when: '1', title: 'Primer paso' }, { when: '2', title: 'Segundo paso' }, { when: '3', title: 'Tercer paso' }] }
    case 'cards': return { layout, title: 'Ideas', cards: [{ title: 'Primera idea', text: 'Una frase que la explica.' }, { title: 'Segunda idea', text: 'Una frase que la explica.' }, { title: 'Tercera idea', text: 'Una frase que la explica.' }] }
    case 'agenda': return { layout, title: 'Contenido', bullets: ['Primer apartado', 'Segundo apartado', 'Tercer apartado'] }
    default: return { layout: 'bullets', title: 'Nueva diapositiva', bullets: ['Primer punto'] }
  }
}

const cut = (s, n) => String(s ?? '').slice(0, n)

/** Texto de un área (una línea por punto) → lista acotada al esquema; las líneas vacías no cuentan. */
export function linesToItems(text, max = LIMITS.bullets, len = LIMITS.bullet) {
  return String(text || '').split('\n').map((l) => l.replace(/^\s*[-•*]\s*/, '').trim()).filter(Boolean).slice(0, max).map((l) => l.slice(0, len))
}

export const itemsToLines = (items) => (items || []).join('\n')

// ── operaciones ──────────────────────────────────────────────────────────────────────────────────────────────────────
// `add` sobre un campo de objeto lo crea o lo sustituye; `set` falla si el campo aún no existe (patch.py).
export const opSet = (i, field, value) => ({ op: 'add', path: `/slides/${i}/${field}`, value })
export const opRemoveField = (i, field) => ({ op: 'remove', path: `/slides/${i}/${field}` })

/** Cambiar un campo de texto con su límite. */
export function opText(i, field, value) {
  const n = { title: LIMITS.title, subtitle: LIMITS.subtitle, left_title: 60, right_title: 60, quote: LIMITS.quote, author: LIMITS.author, notes: LIMITS.notes }[field] || LIMITS.title
  return opSet(i, field, cut(value, n))
}

/** Añadir una diapositiva detrás de `after` (o al final). Devuelve null si ya hay el máximo. */
export function opAdd(slides, layout, after = slides.length - 1) {
  if ((slides || []).length >= LIMITS.slides) return null
  const at = Math.min((slides || []).length, Math.max(0, after + 1))
  return { op: 'add', path: `/slides/${at}`, value: newSlide(layout) }
}

export function opDuplicate(slides, i) {
  if ((slides || []).length >= LIMITS.slides || !slides[i]) return null
  return { op: 'add', path: `/slides/${i + 1}`, value: JSON.parse(JSON.stringify(slides[i])) }
}

/** Borrar (nunca la última: el esquema exige al menos una). */
export function opDelete(slides, i) {
  if ((slides || []).length <= 1 || !slides[i]) return null
  return { op: 'remove', path: `/slides/${i}` }
}

export const opMove = (from, to) => ({ op: 'move_slide', from, to })

/** Cambiar el layout conservando el título y rellenando lo que el nuevo layout necesita. */
export function opsLayout(slide, i, layout) {
  if (!LAYOUTS.includes(layout) || slide.layout === layout) return []
  const base = newSlide(layout)
  const ops = [opSet(i, 'layout', layout)]
  for (const k of ['subtitle', 'bullets', 'left', 'right', 'quote', 'table', 'chart', 'kpis', 'steps', 'cards']) {
    if (k in base && !(k in slide)) ops.push(opSet(i, k, base[k]))
  }
  return ops
}

/** La dibuja el servidor: lleva un tema de Andromeda, usa los diseños nuevos o el modo técnico (igual que `slide_view.themed`). */
export const isThemed = (c) => !!c?.theme?.system || c?.mode === 'technical' || (c?.slides || []).some((s) => s.look || ['kpi', 'timeline', 'cards', 'agenda'].includes(s.layout))

export const opTheme = (name) => (THEMES[name] ? { op: 'add', path: '/theme', value: { ...THEMES[name] } } : null)

/** Imagen (data URL) válida para el esquema: tipo permitido y tamaño. */
export function imageOk(dataUrl) {
  const m = /^data:image\/(png|jpeg|gif|webp);base64,[A-Za-z0-9+/=]+$/.test(String(dataUrl || ''))
  return m && String(dataUrl).length <= LIMITS.imageB64
}

// ── tabla y gráfico (Lote UI-C) ──────────────────────────────────────────────────────────────────────────────────────
/** Cambia una celda (`r` = -1 es la cabecera) y devuelve una tabla nueva acotada al esquema. */
export function setTableCell(table, r, c, value) {
  const t = { header: [...(table?.header || [])], rows: (table?.rows || []).map((x) => [...x]) }
  const v = cut(value, LIMITS.cell)
  if (r < 0) { if (c < LIMITS.tableCols) { while (t.header.length <= c) t.header.push(''); t.header[c] = v } }
  else if (r < LIMITS.tableRows && c < LIMITS.tableCols) { while (t.rows.length <= r) t.rows.push([]); while (t.rows[r].length <= c) t.rows[r].push(''); t.rows[r][c] = v }
  return t
}

/** Añade una fila (+'row') o una columna (+'col') vacías, sin pasar de los límites. null si no cabe. */
export function growTable(table, what) {
  const t = { header: [...(table?.header || [])], rows: (table?.rows || []).map((x) => [...x]) }
  const ncol = Math.max(t.header.length, ...t.rows.map((r) => r.length), 1)
  if (what === 'row') { if (t.rows.length >= LIMITS.tableRows) return null; t.rows.push(Array(ncol).fill('')); return t }
  if (ncol >= LIMITS.tableCols) return null
  t.header.push(''); t.rows.forEach((r) => { while (r.length < ncol) r.push(''); r.push('') })
  return t
}

/** Texto «etiqueta, valor» por línea → gráfico de una serie (lo no numérico se ignora). */
export function chartFromText(text, kind = 'bar', name = 'Serie 1') {
  const pts = String(text || '').split('\n').map((l) => /^(.+?)\s*[,;\t]\s*(-?\d+(?:[.,]\d+)?)\s*$/.exec(l.trim())).filter(Boolean)
    .map((m) => [cut(m[1].trim(), 60), Number(m[2].replace(',', '.'))]).filter(([a, b]) => a && Number.isFinite(b)).slice(0, LIMITS.chartPoints)
  return { kind: ['bar', 'line', 'pie', 'waterfall'].includes(kind) ? kind : 'bar', categories: pts.map((p) => p[0]), series: [{ name: cut(name, 60) || 'Serie 1', values: pts.map((p) => p[1]) }] }
}

export const chartToText = (chart) => (chart?.categories || []).map((c, i) => `${c}, ${chart.series?.[0]?.values?.[i] ?? ''}`).join('\n')

/** Gráfico de diapositiva → spec de chartspec.js (para dibujarlo con ChartBlock). */
export const chartSpec = (chart) => ({ type: chart?.kind === 'waterfall' ? 'bar' : chart?.kind || 'bar', labels: chart?.categories || [], series: (chart?.series || []).map((s) => ({ name: s.name, values: s.values || [] })) })

// ── imágenes como activos con hash (ART2-014) ────────────────────────────────────────────────────────────────────────
const EXT = { 'image/png': 'png', 'image/jpeg': 'jpg', 'image/gif': 'gif', 'image/webp': 'webp' }
/** Nombre del activo: `slide-<16 primeros hex del sha256>.<ext>` (la misma imagen = el mismo activo). null si el tipo no se admite. */
export const imageAssetName = (sha256Hex, mime) => (EXT[mime] && /^[0-9a-f]{64}$/.test(String(sha256Hex)) ? `slide-${sha256Hex.slice(0, 16)}.${EXT[mime]}` : null)
export const assetUrl = (aid, name) => `/api/art/${encodeURIComponent(aid)}/assets/${encodeURIComponent(name)}`
/** Cambia la imagen de la diapositiva i a una referencia (`image_ref`) y quita el data URI si lo había. */
export function opsImageRef(slide, i, name, sha256Hex) {
  const ops = [opSet(i, 'image_ref', { asset: name, sha256: sha256Hex })]
  if (slide && 'image' in slide) ops.push(opRemoveField(i, 'image'))
  return ops
}
/** Origen de la imagen de una diapositiva para el visor: activo referenciado o data URI antiguo. */
export const slideImageSrc = (slide, aid) => (slide?.image_ref?.asset ? assetUrl(aid, slide.image_ref.asset) : (slide?.image || ''))
/** ArrayBuffer → base64 por tramos (con `...` una foto grande desborda la pila). */
export function toBase64(buf) {
  const b = new Uint8Array(buf)
  let s = ''
  for (let i = 0; i < b.length; i += 0x8000) s += String.fromCharCode(...b.subarray(i, i + 0x8000))
  return btoa(s)
}

export async function sha256Hex(buf) {
  const d = await crypto.subtle.digest('SHA-256', buf)
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, '0')).join('')
}

// ── vista de orador (ART2-014) ───────────────────────────────────────────────────────────────────────────────────────
/** Lo que enseña la vista de orador: actual, siguiente, notas y posición. */
export function speakerInfo(slides, i) {
  const list = slides || []
  const k = Math.max(0, Math.min(i, list.length - 1))
  return { index: k, total: list.length, current: list[k] || null, next: list[k + 1] || null, notes: String(list[k]?.notes || '') }
}
/** mm:ss (o h:mm:ss) del tiempo transcurrido. */
export function fmtClock(ms) {
  const s = Math.max(0, Math.floor((Number(ms) || 0) / 1000))
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60
  const two = (n) => String(n).padStart(2, '0')
  return h ? `${h}:${two(m)}:${two(r)}` : `${two(m)}:${two(r)}`
}
