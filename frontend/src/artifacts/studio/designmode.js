/**
 * designmode.js — la barra de diseño por dentro: los cambios se juntan en un borrador, se pintan al momento y se guardan de una vez. Nunca pasa
 * por el modelo. Un borrador es {id: {text, color, background, font, scale, bold, align, space}}; `scale` y `space` multiplican lo que había.
 * Ids: «diapositiva/campo», «mesa/capa» o, en una página, el número del elemento. Sin DOM ni Solid: se prueba con `node --test`.
 */
export const PLAIN = ['title', 'subtitle', 'left_title', 'right_title', 'quote', 'author']
const LISTS = ['bullets', 'left', 'right']
const FIELDS = [...PLAIN, ...LISTS, 'kpis', 'steps', 'cards']
const clamp = (n, lo, hi) => Math.min(hi, Math.max(lo, Math.round(n * 100) / 100))
const HEX = /^#[0-9a-f]{6}$/i

/** Añade cambios a un borrador; los que multiplican se acumulan. Devuelve otro objeto. */
export function merge(draft, ids, changes) {
  const out = { ...draft }
  for (const id of ids) {
    const old = out[id] || {}, next = { ...old, ...changes }
    for (const k of ['scale', 'space']) if (k in changes) next[k] = clamp((old[k] ?? 1) * changes[k], 0.25, 4)
    out[id] = next
  }
  return out
}
export const count = (draft) => Object.keys(draft).length
/** Los tipos que se pueden retocar así. Una presentación de las antiguas, sin tema, no tiene dónde guardar el aspecto de cada campo. */
export const designable = (a, themed) => (a.type === 'slides' ? themed && !!a.content.slides?.length : a.type === 'design' ? (a.content.artboards || []).some((b) => Array.isArray(b.layers)) : a.type === 'page' && !!a.content.html)

// ── presentaciones ──
/** La diapositiva `i` con el borrador puesto. La misma si no hay nada para ella. */
export function paintSlide(slide, draft, i) {
  let out = slide
  for (const [id, ch] of Object.entries(draft)) {
    const cut = id.indexOf('/'), f = id.slice(cut + 1)
    if (Number(id.slice(0, cut)) !== i) continue
    if (f === 'slide') { out = { ...out, look: { ...out.look, slide: { background: ch.background } } }; continue }
    if (!FIELDS.includes(f)) continue
    const { text, background: _, scale, space, ...rest } = ch, was = out.look?.[f] || {}
    if (text !== undefined && PLAIN.includes(f)) out = { ...out, [f]: text }
    const look = { ...was, ...rest, ...(scale ? { scale: clamp((was.scale ?? 1) * scale, 0.5, 2) } : {}), ...(space ? { space: clamp((was.space ?? 1) * space, 0.4, 2.5) } : {}) }
    if (Object.keys(look).length) out = { ...out, look: { ...out.look, [f]: look } }
  }
  return out
}
export const slideOps = (slides, draft) => slides.map((s, i) => [paintSlide(s, draft, i), s, i]).filter(([a, b]) => a !== b).map(([value, , i]) => ({ op: 'set', path: `/slides/${i}`, value }))
/** El mismo campo en todas las diapositivas que lo llevan. */
export const sameField = (slides, id) => { const f = id.slice(id.indexOf('/') + 1); return slides.map((s, i) => [s, i]).filter(([s]) => (Array.isArray(s[f]) ? s[f].length : s[f])).map(([, i]) => `${i}/${f}`) }

// ── mesas con capas ──
const COLOR_KEY = { text: 'color', icon: 'color', badge: 'fill', rect: 'fill', ellipse: 'fill', path: 'fill', line: 'stroke' }
export const colorKey = (l) => (l.type === 'path' && !l.closed ? 'stroke' : COLOR_KEY[l.type])
/** Cambios de una capa en sus propias propiedades. */
export function layerProps(l, ch) {
  const out = {}, k = colorKey(l), letter = ['text', 'badge'].includes(l.type)
  if (ch.color && k) out[k] = ch.color
  if (letter) {
    if (ch.text !== undefined) out.text = ch.text
    if (ch.font) out.font = ch.font
    if (ch.bold !== undefined) out.fontWeight = ch.bold ? 'bold' : 'normal'
    if (ch.align) out.align = ch.align
    if (ch.scale) out.fontSize = Math.max(4, Math.min(500, Math.round((l.fontSize || (l.type === 'badge' ? 24 : 48)) * ch.scale)))
  }
  return out
}
export function paintBoard(board, draft, b) {
  if (!Array.isArray(board?.layers)) return board
  const bg = draft[`${b}/@`]?.background
  let touched = !!bg
  const layers = board.layers.map((l) => { const ch = draft[`${b}/${l.id}`]; if (!ch) return l; touched = true; return { ...l, ...layerProps(l, ch) } })
  return touched ? { ...board, ...(bg ? { background: bg } : {}), layers } : board
}
/** Las capas que se ven igual: mismo tipo y, si es letra, mismo tamaño y peso; si es forma, mismo color. */
export function sameLayer(boards, id) {
  const [b, lid] = [Number(id.slice(0, id.indexOf('/'))), id.slice(id.indexOf('/') + 1)]
  const l = boards[b]?.layers?.find((x) => x.id === lid)
  if (!l) return [id]
  const sig = (x) => (x.type === 'text' ? `t${x.fontSize || 48}${x.fontWeight || 'normal'}` : `${x.type}${x[colorKey(x)] || ''}`)
  return boards.flatMap((bd, i) => (bd.layers || []).filter((x) => sig(x) === sig(l)).map((x) => `${i}/${x.id}`))
}

// ── páginas ──
const PX = (v) => Number.parseFloat(v) || 0
export const rgbHex = (v) => { const m = /^rgba?\((\d+), (\d+), (\d+)(?:, ([\d.]+))?\)$/.exec(v || ''); return m && m[4] !== '0' ? '#' + m.slice(1, 4).map((x) => Number(x).toString(16).padStart(2, '0')).join('') : '' }
/** Un elemento tal como lo cuenta el visor: lo escribe la página, así que solo se aceptan formas conocidas y tamaños acotados. */
export function pageElement(x) {
  if (!x || !Number.isInteger(x.n) || x.n < 0 || x.n > 20000 || typeof x.style !== 'object' || !x.style) return null
  const s = Object.fromEntries(Object.entries(x.style).filter(([k, v]) => /^[a-z-]{1,20}$/.test(k) && typeof v === 'string' && v.length < 200))
  return { n: x.n, tag: /^[a-z][a-z0-9]{0,15}$/.test(x.tag) ? x.tag : 'div', leaf: x.leaf === true, text: String(x.text || '').slice(0, 2000), style: s }
}
export function pageMessage(m) {
  if (!m || typeof m !== 'object' || m.andromeda !== 'page-design') return null
  if (m.type === 'ready') return { type: 'ready' }
  if (m.type === 'pick') { const el = pageElement(m.el); return el && { type: 'pick', add: m.add === true, el } }
  if (m.type === 'same' && Array.isArray(m.els)) return { type: 'same', els: m.els.slice(0, 200).map(pageElement).filter(Boolean) }
  return null
}
/** Variables de color de la página: con ellas un cambio de tema posterior también alcanza a lo retocado. */
export const pageVars = (html) => { const out = {}; for (const [, k, v] of String(html || '').matchAll(/(--[a-z0-9-]+)\s*:\s*(#[0-9a-f]{6})\b/gi)) out[v.toLowerCase()] ??= `var(${k.toLowerCase()})`; return out }
export function pageEdit(el, ch, vars = {}) {
  const c = (v) => vars[String(v).toLowerCase()] || v, style = {}
  if (ch.color) style.color = c(ch.color)
  if (ch.background) style['background-color'] = c(ch.background)
  if (ch.scale) style['font-size'] = `${clamp(PX(el.style['font-size']) * ch.scale || 16, 6, 400)}px`
  if (ch.space) style.padding = `${clamp(Math.max(4, PX(el.style.padding)) * ch.space, 0, 200)}px`
  if (ch.bold !== undefined) style['font-weight'] = ch.bold ? '700' : '400'
  if (ch.align) style['text-align'] = ch.align
  if (ch.font) style['font-family'] = ch.font
  return { n: el.n, ...(ch.text !== undefined && el.leaf ? { text: ch.text } : {}), ...(Object.keys(style).length ? { style } : {}) }
}

// ── colores ──
/** Los de la guía primero, sin repetir. `byRole`: el valor que se guarda es el papel del tema y no el color, para que siga al tema. */
export function swatchList(guide, byRole) {
  const seen = new Set(), out = []
  for (const [k, v] of [...Object.entries(guide?.colors || {}), ...(guide?.tints || []).map((v) => ['', v])]) {
    if (!HEX.test(v) || seen.has(v.toLowerCase())) continue
    seen.add(v.toLowerCase()); out.push({ role: k, hex: v.toLowerCase(), value: byRole && k ? k : v.toLowerCase() })
  }
  return out
}
export const inGuide = (value, list) => !value || list.some((s) => s.value === value || s.hex === String(value).toLowerCase())
