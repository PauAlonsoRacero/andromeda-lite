/**
 * docmodel.js — Documento (tipo Word): conversión entre los bloques del artefacto ({type: heading|paragraph|list|table|code…})
 * y el HTML del editor enriquecido. Lógica pura (sin DOM real): `nodeToBlocks` recibe cualquier objeto con la forma mínima de
 * un nodo DOM (nodeType, nodeName, childNodes, textContent, getAttribute), así se prueba con node --test.
 * El formato en línea se guarda como Markdown (**negrita**, *cursiva*, `código`), que es lo que entienden DOCX, PDF y HTML.
 */

export const esc = (s) => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')

const LINK = /\[([^\][\n]{1,500})\]\((https?:\/\/[^\s()]{1,2000})\)/g
/** Markdown en línea → HTML del editor (todo lo demás escapado). Los enlaces se apartan antes: una dirección puede llevar asteriscos. */
export function inlineToHtml(text) {
  const links = []
  let t = esc(String(text ?? '').replace(/\u0001/g, '').replace(LINK, (_, label, url) => { links.push(`<a href="${esc(url)}" title="${esc(url)}">${esc(label)}</a>`); return `\u0001${links.length - 1}\u0001` }))
  t = t.replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
  t = t.replace(/(^|[^*])\*([^*]+)\*(?!\*)/g, '$1<i>$2</i>')
  t = t.replace(/`([^`]+)`/g, '<code>$1</code>')
  return t.replace(/\u0001(\d+)\u0001/g, (_, i) => links[i])
}

/** Bloques → HTML que se carga en el área editable. Las imágenes y saltos de página se conservan como marcadores no editables. */
export function blocksToHtml(blocks, opts = {}) {
  return (blocks || []).map((b, i) => withBid(renderBlock(b, i, opts), b)).join('') || '<p><br></p>'
}

/** ART2-006: marca el elemento de nivel superior con el id estable del bloque (si lo tiene). */
export const BID_RE = /^b[a-z0-9]{5,15}$/
const withBid = (html, b) => (b?.id && BID_RE.test(b.id) ? html.replace(/^<(\w+)/, `<$1 data-bid="${esc(b.id)}"`) : html)

function renderBlock(b, i, opts) {
  {
    switch (b.type) {
      case 'heading': { const l = Math.min(3, Math.max(1, b.level || 1)); return `<h${l}>${inlineToHtml(b.text) || '<br>'}</h${l}>` }
      case 'list': {
        if (isChecklist(b)) {
          const lis = (b.items || []).map((it) => `<li data-checked="${it?.checked ? 'true' : 'false'}">${inlineToHtml(it?.text || '') || '<br>'}</li>`).join('')
          return `<ul data-check="1">${lis || '<li data-checked="false"><br></li>'}</ul>`
        }
        const tag = b.ordered ? 'ol' : 'ul'
        const items = (b.items || []).map((it) => `<li>${inlineToHtml(typeof it === 'string' ? it : it?.text || '') || '<br>'}</li>`).join('')
        return `<${tag}>${items || '<li><br></li>'}</${tag}>`
      }
      case 'table': {
        const head = (b.header || []).length ? `<tr>${b.header.map((c) => `<th>${inlineToHtml(c)}</th>`).join('')}</tr>` : ''
        const rows = (b.rows || []).map((r) => `<tr>${r.map((c) => `<td>${inlineToHtml(c ?? '')}</td>`).join('')}</tr>`).join('')
        return `<table><tbody>${head}${rows}</tbody></table>`
      }
      case 'toc': return '<div class="doc-toc" contenteditable="false" data-toc="1"></div>'
      case 'footnote': return `<p class="doc-footnote" data-source="${BID_RE.test(b.source) ? b.source : ''}">${inlineToHtml(b.text) || '<br>'}</p>`
      case 'callout': return `<p class="doc-callout" data-tone="${TONES.includes(b.tone) ? b.tone : 'info'}">${inlineToHtml(b.text) || '<br>'}</p>`
      case 'chart':
        if (opts.chartUrl && b.id && BID_RE.test(b.id)) return `<figure contenteditable="false" class="doc-keep doc-chart" data-keep="${esc(b.id)}">${b.text ? `<div class="doc-cap">${esc(b.text)}</div>` : ''}<img src="${esc(opts.chartUrl(b.id))}" alt="${esc(chartAlt(b.chart))}"></figure>`
        return keepHtml(b, i, `▦ ${b.text || chartAlt(b.chart)}`)
      case 'code': return `<pre>${esc(b.text)}</pre>`
      case 'image':
        if (opts.assetUrl && b.path) return imageHtml(opts.assetUrl(b.path), b.path, b.alt)
        // falls through
      case 'page_break':
        return keepHtml(b, i, b.type === 'image' ? (b.alt || b.path || 'imagen') : '— salto de página —')
      default: return `<p>${inlineToHtml(b.text) || '<br>'}</p>`
    }
  }
}

/** Pieza que se ve pero no se escribe: vuelve al modelo tal como era. */
const keepHtml = (b, i, text) => `<div contenteditable="false" data-keep="${b.id && BID_RE.test(b.id) ? esc(b.id) : i}" class="doc-keep">${esc(text)}</div>`
export const TONES = ['info', 'positive', 'warning', 'negative']
/** El gráfico en una frase, para quien no lo ve. */
export const chartAlt = (c) => (c?.series || []).map((s) => `${s.name}: ${(s.values || []).map((v, k) => `${c.categories?.[k] ?? ''} ${v}`.trim()).join(', ')}`).join('. ').slice(0, 600)

const ELEMENT = 1, TEXT = 3

/** Texto en línea de un nodo, con negrita/cursiva/código en Markdown. */
export function inlineOf(node) {
  if (!node) return ''
  if (node.nodeType === TEXT) return String(node.textContent || '').replace(/ /g, ' ')
  if (node.nodeType !== ELEMENT) return ''
  const name = String(node.nodeName || '').toUpperCase()
  if (name === 'BR') return '\n'
  const inner = Array.from(node.childNodes || []).map(inlineOf).join('')
  if (!inner.trim()) return inner
  if (name === 'B' || name === 'STRONG') return `**${inner}**`
  if (name === 'I' || name === 'EM') return `*${inner}*`
  if (name === 'CODE') return '`' + inner + '`'
  if (name === 'A') {
    const url = String(node.getAttribute?.('href') || '')
    return /^https?:\/\/[^\s()]{1,2000}$/.test(url) && !/[\][\n]/.test(inner) ? `[${inner}](${url})` : inner
  }
  const st = typeof node.getAttribute === 'function' ? String(node.getAttribute('style') || '') : ''
  if (/font-weight:\s*(bold|[6-9]00)/.test(st)) return `**${inner}**`        // WebKit a veces pone negrita como estilo
  if (/font-style:\s*italic/.test(st)) return `*${inner}*`
  return inner
}

const clean = (s) => s.replace(/\*\*\s*\*\*/g, '').replace(/\n+$/, '').slice(0, 4000)

/**
 * Contenido del editor → bloques del artefacto. `kept` son los bloques originales (para recuperar imágenes y saltos marcados
 * con data-keep). Siempre devuelve al menos un párrafo (el esquema exige minItems 1).
 */
export function nodeToBlocks(root, kept = []) {
  const out = []
  const seen = new Set()                      // ART2-006: un id solo vale para el primer elemento que lo lleva (Enter clona atributos)
  const emit = (n, b) => {
    const attr = typeof n?.getAttribute === 'function' ? n.getAttribute('data-bid') : null
    const id = b.id || attr
    if (id && BID_RE.test(id) && !seen.has(id)) { seen.add(id); out.push({ ...b, id }) } else { const { id: _drop, ...rest } = b; out.push(rest) }
  }
  let suelto = ''
  const vaciar = () => { if (suelto.trim()) out.push({ type: 'paragraph', text: clean(suelto.trim()) }); suelto = '' }
  for (const n of Array.from(root?.childNodes || [])) {
    if (n.nodeType === TEXT) { suelto += n.textContent || ''; continue }
    if (n.nodeType !== ELEMENT) continue
    const name = String(n.nodeName).toUpperCase()
    if (['B', 'STRONG', 'I', 'EM', 'CODE', 'SPAN', 'A', 'BR'].includes(name)) { suelto += inlineOf(n); continue }
    vaciar()
    if (name === 'DIV' && n.getAttribute?.('data-toc') === '1') { emit(n, { type: 'toc' }); continue }
    const source = n.getAttribute?.('data-source')
    if (name === 'P' && BID_RE.test(source)) {
      emit(n, { type: 'footnote', source, text: clean(inlineOf(n).trim()) })
      continue
    }
    const tone = n.getAttribute?.('data-tone')
    if (name === 'P' && TONES.includes(tone)) { emit(n, { type: 'callout', tone, text: clean(inlineOf(n).trim()) }); continue }
    const img = typeof n.getAttribute === 'function' ? n.getAttribute('data-img') : null
    if (img) { emit(n, { type: 'image', path: img, ...(n.getAttribute('data-alt') ? { alt: n.getAttribute('data-alt') } : {}) }); continue }
    const keep = typeof n.getAttribute === 'function' ? n.getAttribute('data-keep') : null
    const k0 = keep != null ? (kept.find((b) => b?.id && b.id === keep) ?? kept[+keep]) : null
    if (k0) { emit(n, k0); continue }
    if (/^H[1-6]$/.test(name)) { emit(n, { type: 'heading', level: Math.min(3, +name[1]), text: clean(inlineOf(n).trim()) }); continue }
    if (name === 'UL' && typeof n.getAttribute === 'function' && n.getAttribute('data-check')) {
      const items = Array.from(n.childNodes || []).filter((c) => String(c.nodeName).toUpperCase() === 'LI')
        .map((li) => ({ text: clean(inlineOf(li).trim()), checked: li.getAttribute?.('data-checked') === 'true' })).filter((x) => x.text || x.checked)
      emit(n, { type: 'list', items: items.length ? items : [{ text: '', checked: false }] })
      continue
    }
    if (name === 'UL' || name === 'OL') {
      const items = Array.from(n.childNodes || []).filter((c) => String(c.nodeName).toUpperCase() === 'LI').map((li) => clean(inlineOf(li).trim())).filter(Boolean)
      if (items.length) emit(n, { type: 'list', ordered: name === 'OL', items })
      continue
    }
    if (name === 'TABLE') {
      const rows = []
      let header = null
      const walk = (el) => {
        for (const c of Array.from(el.childNodes || [])) {
          const cn = String(c.nodeName).toUpperCase()
          if (cn === 'TR') {
            const cells = Array.from(c.childNodes || []).filter((x) => ['TD', 'TH'].includes(String(x.nodeName).toUpperCase()))
            const vals = cells.map((x) => clean(inlineOf(x).trim()))
            if (!header && cells.length && cells.every((x) => String(x.nodeName).toUpperCase() === 'TH')) header = vals
            else rows.push(vals)
          } else if (['TBODY', 'THEAD', 'TFOOT'].includes(cn)) walk(c)
        }
      }
      walk(n)
      emit(n, { type: 'table', ...(header ? { header } : {}), rows })
      continue
    }
    if (name === 'HR') { emit(n, { type: 'page_break' }); continue }
    if (name === 'PRE') { emit(n, { type: 'code', text: String(n.textContent || '').slice(0, 4000) }); continue }
    const txt = clean(inlineOf(n).trim())
    if (txt || name === 'P' || name === 'DIV') emit(n, { type: 'paragraph', text: txt })
  }
  vaciar()
  const sinVacios = out.filter((b, i) => !(b.type === 'paragraph' && !b.text && i === out.length - 1 && out.length > 1))
  return sinVacios.length ? sinVacios : [{ type: 'paragraph', text: '' }]
}

/** HTML de una tabla vacía de f×c (con fila de cabecera) para insertar desde la barra. */
export function tableHtml(filas = 3, cols = 3) {
  const th = `<tr>${Array.from({ length: cols }, (_, i) => `<th>Columna ${i + 1}</th>`).join('')}</tr>`
  const td = Array.from({ length: filas }, () => `<tr>${Array.from({ length: cols }, () => '<td><br></td>').join('')}</tr>`).join('')
  return `<table><tbody>${th}${td}</tbody></table><p><br></p>`
}

/** Recuento para la barra de estado: palabras y caracteres del texto de los bloques. */
export function stats(blocks) {
  const txt = (blocks || []).map((b) => b.text || (b.items || []).map((i) => (typeof i === 'string' ? i : i?.text || '')).join(' ')
    || [...(b.header || []), ...(b.rows || []).flat()].join(' ')).join(' ').replace(/[*`]/g, '')
  const words = txt.trim() ? txt.trim().split(/\s+/).length : 0
  return { words, chars: txt.length }
}

/** Lista de tareas: una lista cuyos elementos son objetos con `checked` (el esquema admite objetos en `items`). */
export const isChecklist = (b) => b?.type === 'list' && !b.ordered && (b.items || []).length > 0 && (b.items || []).every((it) => it && typeof it === 'object' && 'checked' in it)

/** HTML de una lista de tareas vacía para insertar desde la barra. */
export const checklistHtml = () => '<ul data-check="1"><li data-checked="false"><br></li></ul>'

/** Marca o desmarca un elemento de una lista de tareas (devuelve bloques nuevos; no muta). */
export function toggleChecked(blocks, bi, ii) {
  return (blocks || []).map((b, k) => (k !== bi || !isChecklist(b) ? b
    : { ...b, items: b.items.map((it, j) => (j === ii ? { ...it, checked: !it.checked } : it)) }))
}

/** Índice del documento para el selector «Pestaña ▾»: los encabezados en orden (con su nivel). */
export function outline(blocks) {
  return (blocks || []).map((b, i) => [b, i]).filter(([b]) => b?.type === 'heading')
    .map(([b, i]) => ({ i, level: Math.min(3, Math.max(1, b.level || 1)), text: String(b.text || '').replace(/[*`]/g, '').trim() || '—' }))
}

/** Nombre de asset libre para una imagen nueva del documento (img-1.png, img-2.jpg…), respetando la extensión. */
export function imageAssetName(fileName, assets = []) {
  const ext = (String(fileName || '').toLowerCase().match(/\.(png|jpe?g|gif|webp)$/) || [])[1]
  if (!ext) return null
  const used = new Set((assets || []).map((a) => a?.name || a))
  let n = 1
  while (used.has(`img-${n}.${ext}`)) n++
  return `img-${n}.${ext}`
}

/** Figura no editable de una imagen del documento (asset del artefacto); `nodeToBlocks` la lee por data-img. */
export const imageHtml = (url, name, alt = '') =>
  `<figure contenteditable="false" class="doc-keep doc-img" data-img="${esc(name)}"${alt ? ` data-alt="${esc(alt)}"` : ''}><img src="${esc(url)}" alt="${esc(alt)}"></figure>`

// ART2-016: tema del documento (primary → títulos, text/background → página). Solo #rrggbb; lo demás se ignora.
const HEX6 = /^#[0-9a-fA-F]{6}$/
export function themeStyle(theme) {
  const t = theme && typeof theme === 'object' ? theme : {}
  const out = []
  if (HEX6.test(t.background || '')) out.push(`background:${t.background}`)
  if (HEX6.test(t.text || '')) out.push(`color:${t.text}`)
  if (HEX6.test(t.primary || '')) out.push(`--doc-primary:${t.primary}`)
  if (HEX6.test(t.surface || '')) out.push(`--doc-surface:${t.surface}`)
  if (HEX6.test(t.muted || '')) out.push(`--doc-muted:${t.muted}`)
  if (HEX6.test(t.accent || '')) out.push(`--doc-accent:${t.accent}`)
  return out.join(';')
}
