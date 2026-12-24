/** envutils.js — 15-dic: utilidades de IA propias de cada entorno (las mismas ids que `backend/app/artifacts/env_llm.UTILITIES`).
 * Cada una pide al LLM local una PROPUESTA (texto) sobre el artefacto o la selección; aplicarla pasa por el agente o la persona. */
export const ENV_UTILS = {
  docs: ['summary', 'improve', 'actions', 'translate_en'],
  slides: ['notes', 'titles', 'outline'],
  sheet: ['explain', 'formula', 'check'],
  data: ['explain', 'charts', 'quality'],
  page: ['explain', 'improve', 'test'],
  design: ['alt', 'copy', 'a11y'],
  whiteboard: ['group', 'summary', 'gaps'],
}

export const utilsFor = (type) => ENV_UTILS[type] || []

export const CUSTOM_MAX = 500                 // = env_llm.CUSTOM_MAX
export const FILL_MAX_ROWS = 50               // = env_llm.FILL_MAX_ROWS

async function post(url, body, fetchFn) {
  const r = await fetchFn(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  const d = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(d?.detail || `HTTP ${r.status}`)
  return d
}

/** utility = id de ENV_UTILS o 'custom' (con `instruction`, la instrucción propia de la persona; todos los tipos). */
export async function runUtility(aid, utility, { selection = '', model = '', instruction = '', target = null, lang = '' } = {}, fetchFn = fetch) {
  const body = { utility, selection: String(selection || '').slice(0, 20000), model }
  if (target) body.target = target
  if (lang) body.lang = lang
  if (utility === 'custom') body.instruction = String(instruction || '').trim().slice(0, CUSTOM_MAX)
  const d = await post(`/api/art2/${encodeURIComponent(aid)}/assist`, body, fetchFn)
  const ops = Array.isArray(d.ops) ? d.ops : []
  return { text: String(d.text || ''), model: d.model || '', ...(ops.length ? { ops, preview: d.preview || [], base: d.base_revision } : {}),
    ...(d.reason ? { reason: d.reason } : {}), ...(d.skipped ? { skipped: d.skipped } : {}), ...(d.left ? { left: d.left } : {}) }
}

/** Diferencia por palabras [{t: 'same'|'del'|'ins', s}] para la vista previa. Textos muy largos: todo lo viejo y todo lo nuevo. */
export function diffWords(a, b, max = 400) {
  const x = String(a || '').match(/\s+|[^\s]+/g) || [], y = String(b || '').match(/\s+|[^\s]+/g) || []
  const out = []
  const push = (t, s) => { const u = out[out.length - 1]; if (u?.t === t) u.s += s; else if (s) out.push({ t, s }) }
  if (x.length > max || y.length > max) { push('del', x.join('')); push('ins', y.join('')); return out }
  const L = Array.from({ length: x.length + 1 }, () => new Uint16Array(y.length + 1))
  for (let i = x.length - 1; i >= 0; i--) for (let j = y.length - 1; j >= 0; j--) L[i][j] = x[i] === y[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1])
  let i = 0, j = 0
  while (i < x.length || j < y.length) {
    if (i < x.length && j < y.length && x[i] === y[j]) { push('same', x[i]); i++; j++ }
    else if (i < x.length && (j >= y.length || L[i + 1][j] >= L[i][j + 1])) push('del', x[i++])
    else push('ins', y[j++])
  }
  // «compra ya» → «Punto dos»: un espacio suelto entre dos cambios no cuenta como igual (si no, las palabras salen entrelazadas)
  const res = []
  let del = '', ins = ''
  const vaciar = () => { if (del) res.push({ t: 'del', s: del }); if (ins) res.push({ t: 'ins', s: ins }); del = ins = '' }
  out.forEach((d, k) => {
    if (d.t === 'del') del += d.s
    else if (d.t === 'ins') ins += d.s
    else if (!d.s.trim() && del && ins && k < out.length - 1) { del += d.s; ins += d.s }
    else { vaciar(); res.push(d) }
  })
  vaciar()
  return res
}

/** Datos: pregunta en lenguaje natural → {question, sql, columns, rows, truncated, answer}. El SQL se ejecuta en solo lectura en el servidor. */
export const askData = (aid, question, { model = '' } = {}, fetchFn = fetch) =>
  post(`/api/art2/${encodeURIComponent(aid)}/data/ask`, { question: String(question || '').trim().slice(0, 500), model }, fetchFn)

/** Convierte una respuesta de askData en un widget de tabla (o cifra si es 1×1) para añadirlo al panel. */
export function askWidget(widgets, res) {
  const used = new Set((widgets || []).map((w) => w.id))
  let n = 1
  while (used.has(`w${n}`)) n++
  const stat = (res?.columns || []).length === 1 && (res?.rows || []).length === 1
  return { id: `w${n}`, kind: stat ? 'stat' : 'table', title: String(res?.question || '').slice(0, 120), sql: String(res?.sql || '') }
}

/** Hoja: rango por defecto para rellenar la columna de la celda activa: de la primera fila de datos a la última con contenido (máx. 50). */
export function fillRange(sheet, [r, c]) {
  const hr = Number(sheet?.header_rows ?? 1) || 0
  const rows = sheet?.rows || []
  let last = rows.length - 1
  while (last >= hr && !(rows[last] || []).some((v, j) => j !== c && v !== '' && v != null)) last--
  const from = Math.max(hr, Math.min(r, last))
  return { column: c, from_row: from, to_row: Math.max(from, Math.min(last, from + FILL_MAX_ROWS - 1)), header_rows: hr }
}

/** Hoja: pide la PROPUESTA de valores (ops cell_set) para una columna. No guarda nada: se aplica con el parche normal. */
export const fillColumn = (aid, { sheet = '', column, from_row, to_row, header_rows = 1, instruction, model = '' }, fetchFn = fetch) =>
  post(`/api/art2/${encodeURIComponent(aid)}/sheet/fill`, { sheet, column, from_row, to_row, header_rows, instruction: String(instruction || '').trim().slice(0, CUSTOM_MAX), model }, fetchFn)
