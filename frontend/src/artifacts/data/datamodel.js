/**
 * datamodel.js — Panel/Dashboard (Lote UI-C): lógica pura. Widgets del esquema de backend/app/artifacts/kinds/data.py
 * ({id, kind: bar|line|pie|table|stat, title, sql}), la fuente local y la conversión del resultado de una consulta
 * (columnas + filas) al formato de chartspec.js, para dibujarlo con el mismo componente de gráficos del chat.
 */

export const WIDGET_KINDS = ['bar', 'line', 'pie', 'table', 'stat']
export const MAX_WIDGETS = 12
export const SOURCE_EXT = ['csv', 'tsv', 'parquet', 'json', 'xlsx']

/** Fuente válida: archivo local del proyecto con extensión conocida (sin URL). */
export function sourceOk(src) {
  const s = String(src || '').trim()
  if (!s || s.includes('://') || s.startsWith('//')) return false
  return SOURCE_EXT.includes(s.toLowerCase().split('.').pop())
}

/** Widget nuevo con id libre y una consulta de partida que siempre funciona. */
export function newWidget(widgets, kind = 'bar') {
  const used = new Set((widgets || []).map((w) => w.id))
  let n = 1
  while (used.has(`w${n}`)) n++
  const k = WIDGET_KINDS.includes(kind) ? kind : 'table'
  const sql = k === 'stat' ? 'SELECT COUNT(*) AS total FROM data' : 'SELECT * FROM data LIMIT 20'
  return { id: `w${n}`, kind: k, title: '', sql }
}

export const opSource = (src) => (sourceOk(src) ? { op: 'add', path: '/source', value: String(src).trim() } : null)
export const opAddWidget = (widgets, w) => ((widgets || []).length >= MAX_WIDGETS ? null : { op: 'add', path: `/widgets/${(widgets || []).length}`, value: w })
export const opRemoveWidget = (widgets, i) => ((widgets || []).length <= 1 || !widgets[i] ? null : { op: 'remove', path: `/widgets/${i}` })
export function opWidget(i, field, value) {
  if (field === 'kind') return WIDGET_KINDS.includes(value) ? { op: 'add', path: `/widgets/${i}/kind`, value } : null
  if (field === 'title') return { op: 'add', path: `/widgets/${i}/title`, value: String(value ?? '').slice(0, 120) }
  if (field === 'sql') {
    const s = String(value ?? '').trim()
    return s && s.length <= 2000 && /^\s*(select|with)\b/i.test(s) ? { op: 'add', path: `/widgets/${i}/sql`, value: s } : null
  }
  return null
}

const isNum = (v) => typeof v === 'number' && Number.isFinite(v)

/**
 * Resultado de un widget → spec de chartspec ({type, labels, series}). La primera columna no numérica da las etiquetas y
 * cada columna numérica es una serie (la tarta usa solo la primera). null si no hay nada que dibujar.
 */
export function widgetChart(w, maxPoints = 30) {
  if (!w || !['bar', 'line', 'pie'].includes(w.kind) || !w.columns?.length || !w.rows?.length) return null
  const rows = w.rows.slice(0, maxPoints)
  const numCols = w.columns.map((_, c) => c).filter((c) => rows.every((r) => isNum(r[c]) || r[c] == null) && rows.some((r) => isNum(r[c])))
  const labelCol = w.columns.findIndex((_, c) => !numCols.includes(c))
  const series = (labelCol < 0 ? numCols.slice(1) : numCols).slice(0, w.kind === 'pie' ? 1 : 6)
  if (!series.length) return null
  const labels = rows.map((r, i) => String(labelCol < 0 ? (r[numCols[0]] ?? i + 1) : (r[labelCol] ?? '')).slice(0, 40))
  if (w.kind === 'line' && labels.length < 2) return null
  if (labels.every((l) => /^\d{4}-\d\d-01$/.test(l))) labels.forEach((l, i) => { labels[i] = l.slice(0, 7) })     // un dato al mes: el día sobra y no cabe
  const spec = { type: w.kind, title: w.title || '', labels, series: series.map((c) => ({ name: String(w.columns[c]), values: rows.map((r) => (isNum(r[c]) ? r[c] : 0)) })) }
  if (w.kind === 'pie' && spec.series[0].values.some((v) => v < 0)) return null
  return spec
}

/** Cifra de un widget «stat»: el primer número de la primera fila (o el primer valor). */
export function widgetStat(w) {
  const r = w?.rows?.[0]
  if (!r) return null
  const i = r.findIndex(isNum)
  return { value: i >= 0 ? r[i] : r[0], label: String(w.columns?.[i >= 0 ? i : 0] ?? '') }
}
