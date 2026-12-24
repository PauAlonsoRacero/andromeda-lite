/** workflows.js — NEW-52: lógica pura del constructor visual de workflows (NEW-25).
 * El editor trabaja con NODOS (un paso = una tarjeta) y lo que guarda es EXACTAMENTE el formato textual versionado
 * `andromeda-workflow/1` que ejecuta el servidor: no hay un segundo formato ni un segundo motor. La validación de aquí es una
 * ayuda inmediata; la que manda es la del servidor (POST /api/workflows/check) y la simulación (POST /api/workflows/simulate). */
export const FORMAT = 'andromeda-workflow/1'
export const STEP_TYPES = ['tool', 'agent', 'condition', 'approval', 'loop', 'parallel']
export const COND_OPS = ['eq', 'ne', 'contains', 'empty', 'not_empty', 'gt', 'lt']
export const INPUT_TYPES = ['string', 'number', 'integer', 'boolean', 'array', 'object']
export const MAX_LOOP = 50
const ID = /^[A-Za-z][A-Za-z0-9_-]{0,40}$/

/** Todos los ids (anidados incluidos). */
export function allIds(nodes, out = []) {
  for (const n of nodes || []) {
    out.push(n.id)
    for (const sub of children(n)) allIds(sub, out)
  }
  return out
}

/** Listas hijas de un nodo (ramas de condición, cuerpo de bucle, ramas paralelas). */
export function children(n) {
  if (n.type === 'condition') return [n.then || [], n.else || []]
  if (n.type === 'loop') return [n.steps || []]
  if (n.type === 'parallel') return n.branches || []
  return []
}

/** Nodo nuevo con id libre. Las ramas paralelas nacen con dos ramas de un paso de agente (mínimo válido). */
export function blankStep(type, ids = []) {
  const usados = new Set(ids)
  const libre = (pre) => { let i = 1; while (usados.has(pre + i)) i++; usados.add(pre + i); return pre + i }
  const id = libre(type[0])
  switch (type) {
    case 'tool': return { id, type, tool: '', args: [] }
    case 'agent': return { id, type, prompt: '' }
    case 'condition': return { id, type, cond: { left: '', op: 'eq', right: '' }, then: [], else: [] }
    case 'approval': return { id, type, message: '' }
    case 'loop': return { id, type, over: '', as: 'item', max_iter: 10, steps: [] }
    case 'parallel': return { id, type, branches: [[{ id: libre('a'), type: 'agent', prompt: '' }], [{ id: libre('a'), type: 'agent', prompt: '' }]] }
    default: return { id, type }
  }
}

const filas = (obj) => Object.entries(obj || {}).map(([k, v]) => ({ k, v: typeof v === 'string' ? v : JSON.stringify(v) }))
const objeto = (rows) => {
  const o = {}
  for (const r of rows || []) {
    const k = String(r.k || '').trim()
    if (!k) continue
    const v = String(r.v ?? '')
    let val = v
    if (/^\s*[[{]/.test(v)) { try { val = JSON.parse(v) } catch { val = v } }   // JSON mal escrito se guarda como texto (el servidor avisa)
    o[k] = val
  }
  return o
}
const conTimeout = (n, s) => (n.timeout_s !== undefined && n.timeout_s !== '' && n.timeout_s !== null ? { ...s, timeout_s: Number(n.timeout_s) } : s)

/** Nodo del editor → paso del formato textual (solo los campos de su tipo). */
export function stepToDef(n) {
  const b = { id: n.id, type: n.type }
  switch (n.type) {
    case 'tool': return conTimeout(n, { ...b, tool: n.tool || '', args: objeto(n.args) })
    case 'agent': return conTimeout(n, { ...b, prompt: n.prompt || '' })
    case 'approval': return conTimeout(n, { ...b, message: n.message || '' })
    case 'condition': {
      const c = { left: n.cond?.left ?? '', op: n.cond?.op || 'eq' }
      if (!['empty', 'not_empty'].includes(c.op)) c.right = n.cond?.right ?? ''
      return conTimeout(n, { ...b, if: c, then: (n.then || []).map(stepToDef), else: (n.else || []).map(stepToDef) })
    }
    case 'loop': return conTimeout(n, { ...b, over: n.over || '', as: n.as || 'item', max_iter: Number(n.max_iter), steps: (n.steps || []).map(stepToDef) })
    case 'parallel': return conTimeout(n, { ...b, branches: (n.branches || []).map((br) => br.map(stepToDef)) })
    default: return b
  }
}

/** Paso textual → nodo del editor. */
export function stepFromDef(s) {
  const b = { id: s.id, type: s.type, ...(s.timeout_s !== undefined ? { timeout_s: s.timeout_s } : {}) }
  switch (s.type) {
    case 'tool': return { ...b, tool: s.tool || '', args: filas(s.args) }
    case 'agent': return { ...b, prompt: s.prompt || '' }
    case 'approval': return { ...b, message: s.message || '' }
    case 'condition': return { ...b, cond: { left: s.if?.left ?? '', op: s.if?.op || 'eq', right: s.if?.right ?? '' },
      then: (s.then || []).map(stepFromDef), else: (s.else || []).map(stepFromDef) }
    case 'loop': return { ...b, over: s.over || '', as: s.as || 'item', max_iter: s.max_iter, steps: (s.steps || []).map(stepFromDef) }
    case 'parallel': return { ...b, branches: (s.branches || []).map((br) => br.map(stepFromDef)) }
    default: return { ...s }
  }
}

/** Modelo completo del editor → definición textual. `inputs` = filas {name, type, required}; `result` = filas {k, v}. */
export function toDefinition(meta, inputs, nodes, result) {
  const props = {}
  const required = []
  for (const r of inputs || []) {
    const n = String(r.name || '').trim()
    if (!n) continue
    props[n] = { type: INPUT_TYPES.includes(r.type) ? r.type : 'string', ...(r.description ? { description: r.description } : {}) }
    if (r.required) required.push(n)
  }
  const d = { format: FORMAT, id: meta.id, name: meta.name || meta.id, inputs: { type: 'object', properties: props, required },
    outputs: meta.outputs || { type: 'object', properties: {} }, steps: (nodes || []).map(stepToDef), result: objeto(result) }
  if (meta.skill) d.skill = meta.skill
  if (meta.tools) d.tools = meta.tools
  if (meta.provenance) d.provenance = meta.provenance
  return d
}

/** Definición textual → modelo del editor. */
export function fromDefinition(d) {
  const props = d?.inputs?.properties || {}
  const req = new Set(d?.inputs?.required || [])
  return {
    meta: { id: d.id, name: d.name, skill: d.skill, outputs: d.outputs, tools: d.tools, provenance: d.provenance },
    inputs: Object.entries(props).map(([name, p]) => ({ name, type: p.type || 'string', required: req.has(name), ...(p.description ? { description: p.description } : {}) })),
    nodes: (d.steps || []).map(stepFromDef),
    result: filas(d.result),
  }
}

/** Comprobación inmediata en el editor: mismos códigos que el servidor (`wf.p_<código>` en i18n). */
export function localProblems(d) {
  const P = []
  const vistos = new Set()
  const rec = (steps) => {
    for (const s of steps || []) {
      if (!ID.test(s.id || '')) P.push({ code: 'bad_id', step: s.id || '' })
      else if (vistos.has(s.id)) P.push({ code: 'dup_id', step: s.id })
      vistos.add(s.id)
      if (!STEP_TYPES.includes(s.type)) { P.push({ code: 'unknown_type', step: s.id }); continue }
      if (s.type === 'tool' && !s.tool) P.push({ code: 'missing_field', step: s.id })
      if (s.type === 'agent' && !String(s.prompt || '').trim()) P.push({ code: 'missing_field', step: s.id })
      if (s.type === 'loop' && !(Number.isInteger(s.max_iter) && s.max_iter >= 1 && s.max_iter <= MAX_LOOP)) P.push({ code: 'loop_unbounded', step: s.id })
      if (s.type === 'loop' && (!s.over || !(s.steps || []).length)) P.push({ code: 'missing_field', step: s.id })
      if (s.type === 'parallel' && !((s.branches || []).length >= 2 && s.branches.every((b) => b.length))) P.push({ code: 'bad_branches', step: s.id })
      if (s.type === 'condition' && !COND_OPS.includes(s.if?.op)) P.push({ code: 'bad_condition', step: s.id })
      rec(s.then); rec(s.else); rec(s.steps)
      for (const b of s.branches || []) rec(b)
    }
  }
  if (!(d.steps || []).length) P.push({ code: 'no_steps', step: '' })
  rec(d.steps)
  return P
}

/** Operaciones sobre una lista de nodos (devuelven una lista NUEVA). */
export const insertAt = (list, i, node) => [...list.slice(0, i), node, ...list.slice(i)]
export const removeAt = (list, i) => list.filter((_, j) => j !== i)
export function move(list, i, dir) {
  const j = i + dir
  if (j < 0 || j >= list.length) return list
  const out = [...list]
  ;[out[i], out[j]] = [out[j], out[i]]
  return out
}

/** Valor por defecto de una entrada para la simulación, según su tipo. */
export function sampleInputs(inputs) {
  const v = { string: 'ejemplo', number: 1, integer: 1, boolean: false, array: [], object: {} }
  const o = {}
  for (const r of inputs || []) if (r.name) o[r.name] = r.sample !== undefined ? r.sample : v[r.type] ?? ''
  return o
}

/** Clave i18n del consejo de ahorro (NEW-28). */
export const adviceKey = (rec) => 'wf.adv_' + (['promote', 'do_not_promote', 'not_amortized_yet'].includes(rec) ? rec : 'insufficient_data')

/** Texto «clave=valor» por línea ⇄ filas {k, v} (argumentos y resultado en el editor). */
export function parseLines(text) {
  return String(text || '').split('\n').filter((l) => l.includes('=')).map((l) => {
    const i = l.indexOf('=')
    return { k: l.slice(0, i).trim(), v: l.slice(i + 1).trim() }
  }).filter((r) => r.k)
}
export const formatLines = (rows) => (rows || []).map((r) => `${r.k}=${r.v}`).join('\n')

/** Texto «nombre:tipo» por línea ⇄ filas de entradas. Un «?» final la hace opcional. */
export function parseInputs(text) {
  return String(text || '').split('\n').map((l) => l.trim()).filter(Boolean).map((l) => {
    const [n, tp = 'string'] = l.split(':').map((x) => x.trim())
    const opt = tp.endsWith('?')
    const type = tp.replace(/\?$/, '')
    return { name: n, type: INPUT_TYPES.includes(type) ? type : 'string', required: !opt }
  }).filter((r) => r.name)
}
export const formatInputs = (rows) => (rows || []).map((r) => `${r.name}:${r.type}${r.required ? '' : '?'}`).join('\n')

/** Lista anidada del modelo por ruta (['nodes', 0, 'then'] …). */
export function getAt(obj, path) {
  return path.reduce((o, k) => (o == null ? o : o[k]), obj)
}
