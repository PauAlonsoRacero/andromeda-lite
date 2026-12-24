/**
 * lineage.js — «¿De dónde salió esta respuesta?» (MLOps fase 5). Lógica pura, sin DOM.
 * Solo lista lo que el mensaje realmente guardó en sus metadatos; lo que falta no se rellena ni se supone.
 * rows: [{key, value}] con key = clave i18n sin prefijo («model», «skill», «rag», «memories», «files», «tools», «strategy», «latency», «variant», «request»).
 */
const MAX_LIST = 6

function list(items, max = MAX_LIST) {
  const a = items.filter(Boolean).map(String)
  return a.length > max ? `${a.slice(0, max).join(', ')} +${a.length - max}` : a.join(', ')
}

export function lineageRows(meta) {
  const m = meta || {}
  const rows = []
  const models = m.models_used && typeof m.models_used === 'object' ? [...new Set(Object.values(m.models_used))] : []
  if (models.length) rows.push({ key: 'model', value: list(models) })
  if (m.strategy_used) rows.push({ key: 'strategy', value: String(m.strategy_used) })
  if (m.skill_used) rows.push({ key: 'skill', value: String(m.skill_used) })
  if (Array.isArray(m.rag_sources) && m.rag_sources.length) rows.push({ key: 'rag', value: list(m.rag_sources) })
  if (Array.isArray(m.memories_used) && m.memories_used.length) rows.push({ key: 'memories', value: String(m.memories_used.length) })
  const paths = (Array.isArray(m.file_actions) ? m.file_actions : []).map(a => a?.path || a?.dst).filter(Boolean)
  for (const s of Array.isArray(m.agent_steps) ? m.agent_steps : []) {       // archivos tocados por el agente (argumentos guardados)
    const p = s?.args && (s.args.path || s.args.dst)
    if (p && s.kind !== 'plan' && s.ok !== false) paths.push(p)
  }
  if (paths.length) rows.push({ key: 'files', value: list([...new Set(paths)]) })
  // Pasos del agente guardados por el chat: {n, name, kind, ok}; el plan no es una herramienta
  const tools = (Array.isArray(m.agent_steps) ? m.agent_steps : []).filter(s => s?.name && s.kind !== 'plan').map(s => s.name)
  if (tools.length) rows.push({ key: 'tools', value: `${tools.length} · ${list([...new Set(tools)])}` })
  if (Number.isFinite(m.latency_ms)) rows.push({ key: 'latency', value: `${Math.round(m.latency_ms)} ms` })
  if (m.ab_experiment && m.ab_variant) rows.push({ key: 'variant', value: `${m.ab_experiment} · ${m.ab_variant}` })
  if (m.request_id) rows.push({ key: 'request', value: String(m.request_id).slice(0, 12) })
  return rows
}
