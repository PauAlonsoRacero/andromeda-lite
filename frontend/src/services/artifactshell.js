/**
 * artifactshell.js — Lote UI-C: lógica pura del marco «Crear» al estilo Claude (barra superior, columna de chat, lienzo con
 * barra flotante). Sin DOM: zoom, menú del título, copia de título, sistemas de diseño, navegación del modo presentar y la
 * ficha de cada tipo (frase guía, estado vacío, herramientas de la píldora). Los entornos solo pintan lo que sale de aquí.
 */

/** Pasos de zoom del lienzo (en %), como el selector «100% ▾» de Claude. */
export const ZOOMS = [25, 50, 75, 100, 125, 150, 200, 300]

export const clampZoom = (z) => Math.min(ZOOMS[ZOOMS.length - 1], Math.max(ZOOMS[0], Math.round(Number(z) || 100)))

/** Siguiente paso de zoom hacia arriba (+1) o hacia abajo (−1) desde un zoom cualquiera. */
export function zoomStep(z, dir) {
  const cur = clampZoom(z)
  if (dir > 0) return ZOOMS.find((s) => s > cur) ?? ZOOMS[ZOOMS.length - 1]
  return [...ZOOMS].reverse().find((s) => s < cur) ?? ZOOMS[0]
}

/** Zoom «ajustar» en % para que un lienzo W×H quepa en el hueco (nunca por encima del 100 %). */
export function fitZoom(w, h, availW, availH, pad = 48) {
  if (!w || !h || !availW || !availH) return 100
  return Math.max(ZOOMS[0], Math.min(100, Math.floor(Math.min((availW - pad) / w, (availH - pad) / h) * 100)))
}

/** Ficha de cada tipo: ilustración (icono), frase guía, estado vacío y acción, y si lleva columna de chat abierta al entrar. */
export const SHELL = {
  docs: { icon: 'file', chat: false, pill: ['tab', 'style', 'code', 'table', 'image', 'checklist', 'more'] },
  slides: { icon: 'slides', chat: true, pill: ['text', 'image', 'table', 'chart', 'layouts'] },
  design: { icon: 'palette', chat: true, pill: ['page', 'view', 'select', 'hand', 'text', 'grid', 'note', 'pencil', 'shape'] },
  sheet: { icon: 'grid', chat: false, pill: [] },
  data: { icon: 'chart', chat: true, pill: ['source', 'widget'] },
  whiteboard: { icon: 'board', chat: false, pill: [] },
}
export const shellOf = (type) => SHELL[type] || { icon: 'file', chat: false, pill: [] }

/** Opciones del menú «Título ▾» (en este orden; el separador antes de borrar). */
export const TITLE_MENU = ['rename', 'duplicate', 'export', 'history', 'sep', 'delete']

/** Título de la copia: «X (copia)», «X (copia 2)»… sin pasar de 120 caracteres (límite del servidor). */
export function copyTitle(title, word = 'copia', existing = []) {
  const base = String(title || '').replace(new RegExp(`\\s*\\(${word}(?: \\d+)?\\)$`), '').trim() || word
  const used = new Set(existing.map(String))
  let n = 1
  let out
  do {
    const suf = n === 1 ? ` (${word})` : ` (${word} ${n})`
    out = base.slice(0, 120 - suf.length) + suf
    n++
  } while (used.has(out) && n < 100)
  return out
}

/** Título limpio para renombrar: espacios colapsados, máx. 120; '' si queda vacío (no se manda). */
export const cleanTitle = (s) => String(s ?? '').split(/\s+/).filter(Boolean).join(' ').slice(0, 120)

/**
 * «Elegir sistema de diseño…»: paletas locales. Para presentaciones se aplican como tema (mismos colores que THEMES del
 * servidor); para diseño, como fondo del artboard y color de las formas nuevas.
 */
export const DESIGN_SYSTEMS = [
  { id: 'claro', primary: '#3B5BDB', background: '#FFFFFF', text: '#1F2937' },
  { id: 'oscuro', primary: '#74C0FC', background: '#111827', text: '#F3F4F6' },
  { id: 'sobrio', primary: '#0B7285', background: '#F8F9FA', text: '#212529' },
]
export const designSystem = (id) => DESIGN_SYSTEMS.find((d) => d.id === id) || null

/** Modo presentar: tecla → índice siguiente, o 'exit'. null = tecla sin efecto. */
export function presentKey(i, n, key) {
  if (key === 'Escape') return 'exit'
  if (['ArrowRight', 'ArrowDown', 'PageDown', ' ', 'Enter'].includes(key)) return Math.min(n - 1, i + 1)
  if (['ArrowLeft', 'ArrowUp', 'PageUp', 'Backspace'].includes(key)) return Math.max(0, i - 1)
  if (key === 'Home') return 0
  if (key === 'End') return n - 1
  return null
}

/** Formatos de exportación agrupados para el menú «Exportar»: primero los de documento, luego imagen y datos. */
export function exportGroups(formats) {
  const order = ['docx', 'pdf', 'pptx', 'md', 'html', 'xlsx', 'png', 'png@2x', 'png@3x', 'svg', 'pdf-print', 'png-dark', 'png-dark@2x', 'png-dark@3x', 'svg-dark', 'excalidraw', 'd2', 'csv', 'parquet', 'py', 'json']
  return [...(formats || [])].sort((a, b) => (order.indexOf(a) + 1 || 99) - (order.indexOf(b) + 1 || 99))
}

/** Menú de exportar: un renglón por formato y, a su lado, las otras escalas («png@2x» va con «png»). */
export function exportRows(formats) {
  const rows = new Map()
  for (const f of exportGroups(formats)) {
    const key = f.split('@')[0]
    if (!rows.has(key)) rows.set(key, { fmt: key, scales: [] })
    if (f !== key) rows.get(key).scales.push(f)
  }
  return [...rows.values()]
}
const FORMAT_NAMES = { excalidraw: 'Excalidraw', d2: 'D2', py: 'Python (marimo)', parquet: 'Parquet' }
/** Nombre que se enseña: «PDF · imprenta», «SVG · oscuro»… `ta` pone el idioma. */
export function formatName(f, ta) {
  const [base, extra] = f.split('-')
  return (FORMAT_NAMES[base] || base.toUpperCase()) + (extra ? ` · ${ta(`st.x_${extra}`)}` : '')
}

/** Archivo inicial («Empezar desde un archivo»): solo texto y tablas pequeñas; devuelve el texto a mandar al chat o un error. */
export const START_FILE_MAX = 200_000
export function startFileText(name, text) {
  const ext = String(name || '').toLowerCase().split('.').pop()
  if (!['txt', 'md', 'markdown', 'csv', 'tsv', 'json', 'html', 'htm'].includes(ext)) return { error: 'type' }
  const s = String(text ?? '')
  if (!s.trim()) return { error: 'empty' }
  return { text: s.length > START_FILE_MAX ? s.slice(0, START_FILE_MAX) : s, truncated: s.length > START_FILE_MAX }
}

/** Parches para aplicar un sistema de diseño: tema en presentaciones; fondo de cada página con capas en diseño. */
export function designSystemOps(type, content, ds) {
  if (!ds) return []
  if (type === 'slides') return [{ op: 'add', path: '/theme', value: { primary: ds.primary, background: ds.background, text: ds.text } }]
  if (type === 'design') {
    return (content?.artboards || []).map((b, i) => (Array.isArray(b.layers) ? { op: 'add', path: `/artboards/${i}/background`, value: ds.background.toLowerCase() } : null)).filter(Boolean)
  }
  return []
}

/** ¿Se puede dibujar este spec de chartspec con ChartBlock? (al menos una etiqueta, 2 en líneas, tarta con suma > 0). */
export function chartOk(spec) {
  const n = spec?.labels?.length || 0
  if (!n || !spec.series?.length || spec.series.some((s) => (s.values || []).length !== n || s.values.some((v) => !Number.isFinite(v)))) return false
  if (spec.type === 'line' && n < 2) return false
  if (spec.type === 'pie') { const v = spec.series[0].values; return v.every((x) => x >= 0) && v.reduce((a, b) => a + b, 0) > 0 }
  return true
}

// ───────────── ART2-018: empezar desde archivos reales (docx, pdf, pptx, xlsx…) ─────────────
/** Extensión → tipo de artefacto que crea el importador del servidor (POST /api/art/import). */
export const IMPORT_TYPES = { xlsx: 'sheet', xlsm: 'sheet', csv: 'sheet', tsv: 'sheet', docx: 'docs', docm: 'docs', pdf: 'docs', pptx: 'slides', pptm: 'slides' }
/** Formatos binarios: SIEMPRE se importan en el servidor (límites y análisis antes de abrir); csv/tsv siguen siendo texto de contexto salvo petición. */
const BINARY_IMPORT = new Set(['xlsx', 'xlsm', 'docx', 'docm', 'pdf', 'pptx', 'pptm'])
export const IMPORT_MAX = 20 * 1024 * 1024

/** ¿Qué hacer con el archivo elegido? {mode:'text'} (contexto del chat), {mode:'import', type} o {error}. El contenido nunca se interpreta aquí. */
export function classifyStartFile(name, size = 0, { asArtifact = false } = {}) {
  const ext = String(name || '').toLowerCase().split('.').pop()
  if (BINARY_IMPORT.has(ext) || (asArtifact && (ext === 'csv' || ext === 'tsv'))) {
    if (size > IMPORT_MAX) return { error: 'size' }
    return { mode: 'import', type: IMPORT_TYPES[ext] }
  }
  if (['txt', 'md', 'markdown', 'csv', 'tsv', 'json', 'html', 'htm'].includes(ext)) return { mode: 'text' }
  return { error: 'type' }
}

/** Base64 por trozos (sin desbordar la pila con archivos grandes). */
export function toBase64(bytes) {
  const u = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes)
  let bin = ''
  for (let i = 0; i < u.length; i += 0x8000) bin += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000))
  return btoa(bin)
}

export const importBody = (name, bytes, { title = '', dry = false } = {}) => ({ name: String(name || ''), data_b64: toBase64(bytes), title, dry })

/** Resumen legible del informe del importador: lo descartado y las aproximaciones, sin decidir nada por el usuario. */
export function importSummary(report) {
  const d = report?.dropped || []
  const w = report?.warnings || []
  const n = (xs) => xs.reduce((a, x) => a + (x.count || 1), 0)
  return { dropped: n(d), warnings: n(w), codes: [...new Set([...d, ...w].map((x) => x.code))], lines: [...d, ...w].map((x) => `${x.code}: ${x.where}${x.detail ? ' — ' + x.detail : ''}`) }
}

/** Sube el archivo al importador. Lanza {code, detail} si el servidor lo rechaza (zip bomb, XXE, cifrado, límites…). */
export async function importFile(file, { fetchFn = fetch, title = '', dry = false } = {}) {
  const c = classifyStartFile(file.name, file.size, { asArtifact: true })
  if (!c.mode) throw { code: c.error, detail: c.error }
  const r = await fetchFn('/api/art/import', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(importBody(file.name, await file.arrayBuffer(), { title, dry })) })
  const j = await r.json().catch(() => ({}))
  if (!r.ok) throw { code: j.error || String(r.status), detail: j.detail || j.error || '' }
  return j
}
