/**
 * evalmatrix.js — Lógica pura de la matriz de evaluación (MLOps fase 5). Sin DOM.
 * Nunca se comunica solo con color: cada celda lleva símbolo y la nota.
 */
const MARKS = { pass: '✓', fail: '✗', unjudged: '○' }

/** {mark, state, text, regression} para una celda del backend; null = el caso no estaba en esa ejecución. */
export function cellView(cell) {
  if (!cell) return { mark: '', state: 'none', text: '', regression: false }
  const st = cell.status
  const nota = cell.score > 0 ? String(cell.score) : ''
  return { mark: (cell.regression ? '↓' : '') + (MARKS[st] || ''), state: st, text: nota, regression: !!cell.regression }
}

/** Cabecera de una ejecución: etiqueta + tasa de aciertos sobre lo juzgado (null = nada juzgado). */
export function runSummary(run) {
  const judged = (run.pass || 0) + (run.fail || 0)
  return { label: run.label || run.model || `#${run.id}`, rate: run.pass_rate, judged, unjudged: run.unjudged || 0 }
}

/** Agrupa las filas de casos por categoría conservando el orden del backend. */
export function groupByCategory(cases) {
  const out = []
  for (const c of cases || []) {
    let g = out[out.length - 1]
    if (!g || g.category !== c.category) { g = { category: c.category, cases: [] }; out.push(g) }
    g.cases.push(c)
  }
  return out
}

/** Lee un informe JSON elegido por el usuario y lo valida antes de enviarlo (no sube nada si no tiene la forma esperada). */
export function parseReport(text, maxBytes = 2_000_000) {
  if (typeof text !== 'string' || text.length > maxBytes) return { error: 'size' }
  let data
  try { data = JSON.parse(text) } catch { return { error: 'json' } }
  if (!data || !Array.isArray(data.results) || !data.results.length) return { error: 'shape' }
  return { report: data }
}
