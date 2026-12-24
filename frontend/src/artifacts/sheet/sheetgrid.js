/**
 * sheetgrid.js — UX-011 F1 / ART2-012: lógica pura (sin DOM) de la rejilla de la Hoja. Las fórmulas las calcula el backend
 * (GET /api/art/{id}/values?rev=N → {sheets:[{name, values, format}], active, cycles}); aquí: direcciones de celda, pestañas v1/v2,
 * navegación con teclado (rejilla ARIA con tabindex itinerante), ventana de virtualización y las operaciones de parche de una edición.
 */
export const MAX_ROWS = 500
export const MAX_COLS = 26
export const ROW_H = 28
export const OVERSCAN = 6
export const colName = (c) => String.fromCharCode(65 + c)
export const cellRef = (r, c) => `${colName(c)}${r + 1}`

/** «B3» → [fila 2, col 1] (base 0) o null. */
export function parseRef(ref) {
  const m = /^([A-Za-z])([1-9]\d{0,3})$/.exec(String(ref || '').trim())
  return m ? [Number(m[2]) - 1, m[1].toUpperCase().charCodeAt(0) - 65] : null
}

export const isV2 = (content) => !!content && Array.isArray(content.sheets)

/** Pestañas de un contenido v1 (una hoja «Hoja1») o v2. */
export function sheetsOf(content) {
  if (isV2(content)) return content.sheets
  return [{ name: 'Hoja1', columns: content?.columns || 1, rows: content?.rows || [] }]
}

export function activeIndex(content) {
  const n = sheetsOf(content).length
  const a = isV2(content) ? Number(content.active) : 0
  return Number.isInteger(a) && a >= 0 && a < n ? a : 0
}

/** Nombre de pestaña para una referencia: se entrecomilla si no es un identificador simple o parece una celda. */
export function quoteSheet(name) {
  const plain = /^[\p{L}_][\p{L}\p{N}_.]*$/u.test(name) && !/^[A-Za-z]{1,3}\d+$/.test(name)
  return plain ? name : `'${String(name).replace(/'/g, "''")}'`
}

/** Siguiente nombre libre «HojaN». */
export function nextSheetName(content) {
  const used = new Set(sheetsOf(content).map((s) => s.name.toLowerCase()))
  let i = sheetsOf(content).length + 1
  while (used.has(`hoja${i}`)) i++
  return `Hoja${i}`
}

const NUM = /^-?\d+(\.\d+)?$/

/** Operación para escribir una celda. En v2 la referencia lleva la pestaña. Números como número; casillas como lógico. */
export function opCelda(r, c, raw, opts = {}) {
  const { sheet = null, v2 = false, colType = 'auto' } = opts
  const s = String(raw ?? '')
  let v = s
  if (colType === 'checkbox' || colType === 'boolean') v = raw === true || /^(true|verdadero|sí|si|1)$/i.test(s.trim())
  else if (s.trim() !== '' && !s.startsWith('=') && NUM.test(s.trim())) v = Number(s)
  const ref = v2 && sheet ? `${quoteSheet(sheet)}!${cellRef(r, c)}` : cellRef(r, c)
  return { op: 'cell_set', ref, value: v }
}

/** Contenido en bruto de una celda para la barra de fórmulas (la fórmula, no su valor). */
export function rawOf(sheet, r, c) {
  const v = sheet?.rows?.[r]?.[c]
  return v === null || v === undefined ? '' : String(v)
}

/** Lo que se ve en la celda: el valor calculado; errores (#REF!…) tal cual; lógicos como VERDADERO/FALSO. */
export function mostrar(values, r, c) {
  const v = values?.[r]?.[c]
  if (v === null || v === undefined) return ''
  if (typeof v === 'boolean') return v ? '✓' : ''
  return typeof v === 'number' && !Number.isInteger(v) ? String(Math.round(v * 1e6) / 1e6) : String(v)
}

export const esError = (v) => typeof v === 'string' && /^#[A-Z/0!?]+$/.test(v)

export function colType(sheet, c) {
  const d = sheet?.cols?.[c]
  return (d && d.type) || 'auto'
}

const HEX = /^#[0-9a-fA-F]{6}$/
/** Estilo en línea de una celda desde el formato condicional YA validado por el servidor; se vuelve a validar (contenido no confiable). */
export function cfStyle(format, ref) {
  const st = format?.[ref]
  if (!st) return ''
  const out = []
  if (HEX.test(st.bg || '')) out.push(`background:${st.bg}`)
  if (HEX.test(st.color || '')) out.push(`color:${st.color}`)
  if (st.bold === true) out.push('font-weight:600')
  return out.join(';')
}

/** Ventana de filas a pintar (virtualización). Devuelve índices [start, end) y el relleno de arriba y abajo en píxeles. */
export function visibleWindow({ scrollTop = 0, viewportH = 400, total = 0, rowH = ROW_H, overscan = OVERSCAN }) {
  const first = Math.max(0, Math.floor(scrollTop / rowH) - overscan)
  const last = Math.min(total, Math.ceil((scrollTop + viewportH) / rowH) + overscan)
  const start = Math.min(first, total)
  const end = Math.max(start, last)
  return { start, end, padTop: start * rowH, padBottom: Math.max(0, (total - end) * rowH) }
}

/** scrollTop necesario para que la fila `r` quede dentro del área visible (bajo la cabecera fija). */
export function scrollToRow(r, { scrollTop, viewportH, rowH = ROW_H }) {
  const top = r * rowH
  if (top < scrollTop) return top
  if (top + rowH > scrollTop + viewportH) return top + rowH - viewportH
  return scrollTop
}

/** Navegación con teclado SIN edición (patrón ARIA grid). Devuelve [fila, col] o null si la tecla no navega. */
export function nextCell(sel, key, { rows, cols, ctrl = false, page = 10 }) {
  const [r, c] = sel
  const cl = (v, n) => Math.max(0, Math.min(n - 1, v))
  switch (key) {
    case 'ArrowUp': return ctrl ? [0, c] : [cl(r - 1, rows), c]
    case 'ArrowDown': return ctrl ? [rows - 1, c] : [cl(r + 1, rows), c]
    case 'ArrowLeft': return ctrl ? [r, 0] : [r, cl(c - 1, cols)]
    case 'ArrowRight': return ctrl ? [r, cols - 1] : [r, cl(c + 1, cols)]
    case 'Home': return ctrl ? [0, 0] : [r, 0]
    case 'End': return ctrl ? [rows - 1, cols - 1] : [r, cols - 1]
    case 'PageUp': return [cl(r - page, rows), c]
    case 'PageDown': return [cl(r + page, rows), c]
    default: return null
  }
}

/** Tras confirmar una edición: Enter baja, Mayús+Enter sube, Tab va a la derecha, Mayús+Tab a la izquierda. */
export function afterCommit(sel, how, { rows, cols }) {
  const [r, c] = sel
  if (how === 'enter') return [Math.min(rows - 1, r + 1), c]
  if (how === 'shift-enter') return [Math.max(0, r - 1), c]
  if (how === 'tab') return c + 1 < cols ? [r, c + 1] : [Math.min(rows - 1, r + 1), 0]
  if (how === 'shift-tab') return c > 0 ? [r, c - 1] : [Math.max(0, r - 1), cols - 1]
  return [r, c]
}

/** ¿Esta tecla empieza a editar la celda seleccionada? F2/Enter con el contenido; un carácter imprimible lo sustituye. */
export function editStart(e) {
  if (e.ctrlKey || e.metaKey || e.altKey) return null
  if (e.key === 'F2' || e.key === 'Enter') return { replace: false }
  if (e.key === 'Delete' || e.key === 'Backspace') return { clear: true }
  if (e.key && e.key.length === 1 && e.key !== ' ') return { replace: true, text: e.key }
  return null
}

/** Atributos ARIA de la rejilla (filas y columnas cuentan cabeceras: aria-*index parte de 1). */
export function ariaGrid(rows, cols) {
  return { role: 'grid', 'aria-rowcount': rows + 1, 'aria-colcount': cols + 1, 'aria-multiselectable': 'false' }
}

/** Cuántas paradas de tabulación y nodos de celda tiene la rejilla: antes 1 por celda; ahora 1 (tabindex itinerante) y solo la ventana. */
export function gridCost(rows, cols, win) {
  return { tabStopsBefore: rows * cols, tabStopsNow: 1, cellNodesBefore: rows * cols, cellNodesNow: (win.end - win.start) * cols }
}

/** URL de valores: con `rev` el servidor responde inmutable/cacheable y 409 si la revisión ya no es la vigente. */
export const valuesUrl = (id, rev) => `/api/art/${encodeURIComponent(id)}/values?rev=${encodeURIComponent(rev)}`

/** Estado de carga de valores: devuelve la acción a tomar con la respuesta. */
export function valuesAction(status) {
  if (status === 200) return 'use'
  if (status === 409) return 'stale'          // la revisión cambió: llegará otra
  return 'error'
}

/** ART2-009: referencia estructurada de la selección de la Hoja para el agente. v2 (varias pestañas) lleva el nombre de la pestaña;
 *  v1 no. `sel` = [fila, columna] (0-based) o rango [[r1,c1],[r2,c2]]. Fuera de límites (A–Z, 500 filas) → null (no se publica). */
export function sheetSelectionRef(content, sheetName, sel, revision) {
  const pair = Array.isArray(sel?.[0]) ? sel : [sel, sel]
  const [[r1, c1], [r2, c2]] = pair
  const ok = [r1, c1, r2, c2].every((n) => Number.isInteger(n) && n >= 0)
  if (!ok || Math.max(c1, c2) >= MAX_COLS || Math.max(r1, r2) >= MAX_ROWS) return null
  const a = cellRef(Math.min(r1, r2), Math.min(c1, c2)), b = cellRef(Math.max(r1, r2), Math.max(c1, c2))
  const ref = { kind: 'range', range: a === b ? a : `${a}:${b}`, base_revision: revision }
  if (isV2(content)) {
    if (!sheetsOf(content).some((s) => s.name === sheetName)) return null
    ref.sheet = sheetName
  }
  return ref
}

// ── formato de número, barras e iconos, gráficos y cabecera fija ──
export const NUMBER_FORMATS = ['eur', 'usd', 'gbp', 'chf', 'int', 'dec', 'pct']
const CURRENCY = { eur: 'EUR', usd: 'USD', gbp: 'GBP', chf: 'CHF' }
const memo = new Map()
function formatter(kind, lang) {
  const k = `${kind}|${lang}`
  if (!memo.has(k)) {
    memo.set(k, new Intl.NumberFormat(lang, CURRENCY[kind] ? { style: 'currency', currency: CURRENCY[kind], currencyDisplay: 'narrowSymbol', useGrouping: 'always' }
      : kind === 'pct' ? { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 }
        : { useGrouping: 'always', minimumFractionDigits: kind === 'dec' ? 2 : 0, maximumFractionDigits: kind === 'dec' ? 2 : 0 }))
  }
  return memo.get(k)
}
/** Lo que se ve en la celda con el formato de su columna. La cabecera y los textos no se tocan: cambia cómo se enseña, no el número. */
export function mostrarCon(sheet, values, r, c, lang = 'es') {
  const v = values?.[r]?.[c], f = sheet?.cols?.[c]?.format
  if (typeof v !== 'number' || !NUMBER_FORMATS.includes(f) || r < (sheet.header_rows || 0)) return mostrar(values, r, c)
  return formatter(f, lang).format(v)
}

export const ARROWS = { up: '▲', mid: '▶', down: '▼' }
/** Barra de datos de una celda (fracción y color ya calculados por el servidor; se vuelven a comprobar). */
export function barStyle(st) {
  if (!st || !(st.bar >= 0 && st.bar <= 1) || !HEX.test(st.bar_color || '')) return ''
  const w = Math.round(st.bar * 1000) / 10
  return `background:linear-gradient(90deg, color-mix(in srgb, ${st.bar_color} 38%, transparent) ${w}%, transparent ${w}%)`
}

const blank = (v) => v === null || v === undefined || v === ''
/** Tabla que rodea a la celda: hasta la primera fila y la primera columna vacías. → [r1, c1, r2, c2] o null si no hay al menos 2 × 2. */
export function tableAround(values, [r, c] = [0, 0]) {
  const at = (i, j) => values?.[i]?.[j]
  const H = values?.length || 0, W = Math.max(0, ...(values || []).map((x) => x.length))
  if (blank(at(r, c))) { r = 0; c = 0 }
  if (blank(at(r, c))) return null
  let [r1, c1, r2, c2] = [r, c, r, c], grew = true
  const row = (i) => i >= 0 && i < H && Array.from({ length: c2 - c1 + 1 }, (_, k) => at(i, c1 + k)).some((v) => !blank(v))
  const col = (j) => j >= 0 && j < W && Array.from({ length: r2 - r1 + 1 }, (_, k) => at(r1 + k, j)).some((v) => !blank(v))
  while (grew) {
    grew = false
    if (row(r1 - 1)) { r1--; grew = true }
    if (row(r2 + 1)) { r2++; grew = true }
    if (col(c1 - 1)) { c1--; grew = true }
    if (col(c2 + 1)) { c2++; grew = true }
  }
  return r2 > r1 && c2 > c1 ? [r1, c1, r2, c2] : null
}
/** Gráfico para esa tabla: etiquetas y las columnas de números que van seguidas. Se pone a la derecha, debajo de los que ya haya. null si no hay números. */
export function newChart(values, sel, kind, charts = [], cols = []) {
  const b = tableAround(values, sel)
  if (!b) return null
  const [r1, c1, r2, c2] = b
  const numeric = (j) => { const xs = values.slice(r1 + 1, r2 + 1).map((x) => x[j]).filter((v) => !blank(v)); return xs.length > 0 && xs.every((v) => typeof v === 'number') }
  let a = c1 + 1
  while (a <= c2 && !numeric(a)) a++
  if (a > c2) return null
  let z = a
  while (kind !== 'pie' && z < c2 && z - a < 5 && numeric(z + 1) && cols[z + 1]?.format === cols[a]?.format) z++      // euros y porcentajes no comparten eje
  // Debajo de la tabla: a la derecha se saldría de la ventana. 18 filas es lo que ocupa en Excel.
  return { kind, title: String(values[r1]?.[a] ?? '').slice(0, 120), range: `${cellRef(r1, a - 1)}:${cellRef(r2, z)}`, at: cellRef(r2 + 2 + charts.length * 18, c1) }
}
/** Dónde se dibuja un gráfico: fila y columna de su esquina (las columnas pueden pasar de la última de la hoja). */
export function chartAt(g, i) {
  const m = /^([A-Z]{1,2})([1-9]\d{0,3})$/.exec(g.at || '')
  if (m) return [Number(m[2]) - 1, [...m[1]].reduce((n, x) => n * 26 + x.charCodeAt(0) - 64, 0) - 1]
  const end = parseRef(String(g.range).split(':')[1]) || [0, 0], start = parseRef(String(g.range).split(':')[0]) || [0, 0]
  return [start[0] + i * 10, end[1] + 2]
}
/** Operación tipada con el nombre de la pestaña cuando la hoja tiene varias. */
export const viewOp = (sheet, v2, fields) => ({ op: 'sheet_view', ...(v2 ? { sheet: sheet.name } : {}), ...fields })
