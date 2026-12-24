// agentRun.js — estado de un trabajo del agente a partir de sus eventos (puro, probado con node --test).
// Los eventos son los de /api/agent/jobs/{id}: tool, approval, assistant, context, warning, stopped, done…

export const emptyRun = () => ({
  jobId: null, status: 'idle', steps: [], approvals: [], next: 0, lastSeq: -1,
  plan: [], text: '', live: '', phase: null, intent: null, thinking: '', trace: [], activity: null, escalation: null, power: null, error: null, context: null, warnings: [], claims: [], outputs: [], stop: null, toolMode: null, compaction: null, subagents: [], subBudget: null, team: [],
})

const WEB = new Set(['fetch_url', 'web_search'])
const MEM = new Set(['memory_read', 'memory_search', 'memory_write', 'memory_edit', 'memory_forget'])
const DATA = new Set(['query_data'])
const DOCS = new Set(['read_document', 'buscar_en_documentos', 'grep_en_documentos', 'leer_documento'])
const FILES = new Set(['read_file', 'list_dir', 'find_files', 'search_files', 'explore', 'read_image', 'read_tool_result'])

/** Familia de una herramienta (para el icono y para «Usado en esta sesión»). */
export function toolKind(name) {
  if (WEB.has(name)) return 'web'
  if (MEM.has(name)) return 'memory'
  if (DOCS.has(name)) return 'docs'
  if (DATA.has(name)) return 'data'
  if (name === 'update_plan') return 'plan'
  if (name === 'run_command' || name === 'command_output' || name === 'command_stop') return 'exec'   // HAR-A03
  if (name === 'search_chats') return 'chats'
  if (['write_file', 'edit_file', 'apply_patch', 'copy', 'move', 'delete'].includes(name)) return 'write'
  if (FILES.has(name)) return 'files'
  return 'unknown'      // AME-033: MCP, skills y herramientas nuevas ya no se hacen pasar por «files» (la interfaz usa el icono genérico)
}

/** Texto corto de lo que hizo el paso: ruta, URL o consulta. */
export function stepTarget(step) {
  const a = step.args || {}
  const v = a.path || a.file || a.url || a.query || a.pattern || a.command || a.src || a.name || a.doc || ''
  return String(v).slice(0, 80)
}

export function normalizePlan(items) {
  if (!Array.isArray(items)) return []
  return items.map(i => (typeof i === 'string' ? { text: i, status: 'pending' } : { text: String(i?.text || ''), status: i?.status || 'pending', ...(i?.key ? { key: String(i.key) } : {}) }))
    .filter(i => i.text)
}

// ── 16-dic: progreso en vivo estilo Claude (fase, «Pensando», traza ordenada y plan por tipo de tarea) ──────────────────────
export const TRACE_MAX = 60
export const THINKING_MAX = 20000
const LIVE_MAX = 4000
/** Identidad de un archivo entregado: su ruta, o el artefacto del estudio. */
export const outputKey = (o) => (o.artifact ? 'a:' + o.artifact : o.path || '')
/** Añade un `output_created`. Creado y luego retocado en el mismo turno sigue siendo «creado». */
export function addOutput(list, e) {
  const key = outputKey(e)
  if (!key) return list || []
  const prev = (list || []).find(o => outputKey(o) === key)
  const o = { path: e.path, format: e.format, size: e.size, project: e.project || '', ...(e.folder ? { folder: e.folder } : {}),
    ...(e.artifact ? { artifact: e.artifact, title: e.title || '' } : {}), ...(e.op && !(prev && !prev.op) ? { op: e.op } : {}) }
  return (list || []).filter(x => x !== prev).concat([o])
}
/** Lo movido o borrado después ya no se puede abrir: fuera su tarjeta (mismo criterio que `collect_files` del servidor). */
export function dropGone(list, name, args) {
  const gone = String(args?.src || args?.path || '').replace(/^\/+|\/+$/g, '')
  return !gone || !['move', 'delete'].includes(name) ? list : (list || []).filter(o => o.artifact || (o.path !== gone && !o.path.startsWith(gone + '/')))
}
const WRITE_NAMES = new Set(['write_file', 'create_document', 'edit_document', 'create_presentation', 'artifact_create', 'artifact_export', 'env_create_blueprint', 'env_patch_section', 'edit_file', 'apply_patch'])

/** Avanza el plan que vino con la intención (nunca hacia atrás; un plan de update_plan manda sobre este). */
export function advanceIntentPlan(plan, idx) {
  if (!Array.isArray(plan) || !plan.length) return plan
  const cur = plan.findIndex(p => p.status === 'in_progress')
  const doneN = plan.filter(p => p.status === 'done').length
  const target = Math.max(Math.min(idx, plan.length - 1), cur >= 0 ? cur : doneN)
  if (cur === target && plan.slice(0, target).every(p => p.status === 'done')) return plan
  return plan.map((p, i) => ({ ...p, status: i < target ? 'done' : i === target ? 'in_progress' : (p.status === 'done' ? 'done' : 'pending') }))
}
/** Todos los pasos hechos (la tarea terminó bien). */
export function finishPlan(run) {
  if (!run?.intent || run.planSource !== 'intent' || !run.plan?.length) return run
  return { ...run, plan: run.plan.map(p => ({ ...p, status: 'done' })) }
}
function phaseIndex(phase, n, cur) {
  if (phase === 'understanding') return 0
  if (phase === 'planning') return 1
  if (phase === 'tool') return n >= 4 ? Math.max(cur, n - 3) : Math.max(cur, 1)
  if (phase === 'writing') return n - 1
  return cur
}

/** Reparto del orquestador → tarjetas de agentes. Un reparto ampliado conserva lo que ya llevaba cada una. */
function mergeTeam(team, e) {
  const card = (x) => ({ id: String(x.id || ''), agent: String(x.agent || ''), title: String(x.title || ''), after: Array.isArray(x.after) ? x.after : [], state: 'queued' })
  const fresh = (Array.isArray(e.tasks) ? e.tasks : []).filter(x => x && x.id).map(card)
  if (e.add) return [...(team || []), ...fresh.filter(c => !(team || []).some(o => o.id === c.id))]
  const old = new Map((team || []).map(c => [c.id, c]))
  return fresh.map(c => (old.has(c.id) ? { ...c, ...old.get(c.id) } : c))
}
/** Lo que hace ahora un agente: solo cambia su tarjeta. */
function agentLive(card, ev) {
  if (ev.type === 'tool_start') return { ...card, activity: { name: ev.name, kind: toolKind(ev.name), target: ev.target || '' } }
  if (ev.type === 'tool') return { ...card, activity: null, live: '' }
  if (ev.type === 'assistant_delta') return { ...card, activity: null, live: ((card.live || '') + (ev.text || '')).slice(-LIVE_MAX) }
  if (ev.type === 'assistant') return { ...card, activity: null, live: '', say: ev.calls > 0 ? String(ev.text || '').slice(0, 600) : '' }
  if (ev.type === 'phase') return { ...card, phase: String(ev.phase || '') }
  return card
}

export function planProgress(plan) {
  const total = plan.length
  const done = plan.filter(i => i.status === 'done').length
  const idx = plan.findIndex(i => i.status === 'in_progress')
  return { done, total, current: idx >= 0 ? idx + 1 : null }
}

/**
 * Reductor idempotente (AME-033). El cursor `next` es monótono: una respuesta con `next <= run.next` ya está aplicada
 * (sondeo repetido o llegado tarde) y se ignora entera. Un evento con `seq` numérico ≤ al último visto, o un paso `tool`
 * con `id` ya registrado, se descarta. Los arrays se copian solo si el sondeo trae algo que los modifica (copy-on-write).
 */
export function applyEvents(run, events, next) {
  const list = Array.isArray(events) ? events : []
  if (typeof next === 'number' && next <= (run.next || 0) && (run.next || 0) > 0) return run          // respuesta vieja o repetida
  if (!list.length) return typeof next === 'number' && next !== run.next ? { ...run, next } : run
  const r = { ...run }
  const owned = new Set()
  const own = (k) => { if (!owned.has(k)) { r[k] = [...(r[k] || [])]; owned.add(k) } return r[k] }
  let seenIds  // Solo se necesita en lotes que contienen resultados de herramientas.
  let lastSeq = Number.isFinite(run.lastSeq) ? run.lastSeq : -1
  for (let e of list) {
    if (!e || typeof e !== 'object') continue
    if (typeof e.seq === 'number') { if (e.seq <= lastSeq) continue; lastSeq = e.seq }
    let by = null                                   // tarjeta del agente que hizo el paso (reparto de Code)
    if (e.type === 'orchestration') { r.team = mergeTeam(r.team, e); owned.add('team'); r.plan = []; r.planSource = null; r.activity = null; continue }
    if (e.type === 'agent_start' || e.type === 'agent_event' || e.type === 'agent_done') {
      const team = own('team')
      let i = team.findIndex(c => c.id === e.task_id)
      if (i < 0) i = team.push({ id: String(e.task_id || ''), agent: String(e.agent || ''), title: String(e.title || ''), after: [], state: 'running' }) - 1
      if (e.type === 'agent_start') { team[i] = { ...team[i], state: 'running', title: e.title || team[i].title, model: e.model || '', since: Date.now() }; continue }
      if (e.type === 'agent_done') {
        const { live, activity, phase, say, since, ...rest } = team[i]
        team[i] = { ...rest, state: String(e.state || 'done'), stop: String(e.stop || ''), ms: e.ms ?? null, tokens: e.tokens ?? null, report: String(e.report || ''), files: Array.isArray(e.files) ? e.files : [] }
        continue
      }
      by = team[i]
      if (!e.ev || typeof e.ev !== 'object') continue
      team[i] = agentLive(by, e.ev)
      if (e.ev.type !== 'tool') continue
      e = { ...e.ev, id: e.ev.id != null ? `${by.id}:${e.ev.id}` : undefined }      // cada agente numera sus pasos
    }
    if (e.type === 'phase') {
      r.phase = String(e.phase || '')
      if (r.planSource === 'intent') {
        const cur = Math.max(0, (r.plan || []).findIndex(p => p.status === 'in_progress'))
        r.plan = advanceIntentPlan(r.plan, phaseIndex(r.phase, r.plan.length, cur))
      }
      continue
    } else if (e.type === 'intent') {
      r.intent = { kind: String(e.kind || 'open'), label_key: e.label_key || `intent.${e.kind || 'open'}`, confidence: e.confidence ?? null }
      if (!(r.plan || []).length) { r.plan = normalizePlan(e.plan); r.planSource = 'intent' }
      continue
    } else if (e.type === 'thinking_delta') {
      const txt = String(e.text || '')
      r.thinking = ((r.thinking || '') + txt).slice(-THINKING_MAX)
      const tr = own('trace'), last = tr[tr.length - 1]
      if (last && last.kind === 'thinking' && last.open) tr[tr.length - 1] = { ...last, text: (last.text + txt).slice(-THINKING_MAX) }
      else tr.push({ kind: 'thinking', text: txt, open: true, ms: null, round: e.round ?? null })
      if (tr.length > TRACE_MAX) tr.splice(0, tr.length - TRACE_MAX)
      continue
    } else if (e.type === 'thinking_done') {
      const tr = own('trace')
      for (let k = tr.length - 1; k >= 0; k--) if (tr[k].kind === 'thinking' && tr[k].open) { tr[k] = { ...tr[k], open: false, ms: e.ms ?? null }; break }
      continue
    }
    if (e.type === 'assistant_delta') {
      r.live = (r.live || '') + (e.text || '')       // texto en streaming (20.1); se descarta al llegar la respuesta final o una herramienta
      r.activity = null                              // está escribiendo la respuesta: el texto en pantalla ya lo dice
    } else if (e.type === 'tool_start') {
      r.activity = { name: e.name, kind: toolKind(e.name), target: e.target || '' }       // lo que hace AHORA (llega antes del resultado)
      const tr = own('trace')
      tr.push({ kind: 'tool', name: e.name, toolKind: toolKind(e.name), target: e.target || '', state: 'active', result: '' })
      if (tr.length > TRACE_MAX) tr.splice(0, tr.length - TRACE_MAX)
    } else if (e.type === 'tool') {
      if (e.ok === true) r.outputs = dropGone(r.outputs, e.name, e.args)
      if (e.id != null) {
        seenIds ??= new Set((run.steps || []).map(s => s.id).filter(id => id != null))
        if (seenIds.has(e.id)) continue
        seenIds.add(e.id)
      }
      r.live = ''
      r.activity = null
      const steps = own('steps')
      const said = by ? by.say : r.say
      steps.push({ n: steps.length + 1, ...(by ? { agent: by.id } : {}), ...(e.id != null ? { id: e.id } : {}), name: e.name, kind: toolKind(e.name), args: e.args || {}, ok: e.ok !== false, result: e.result || '',
        ...(e.ms > 0 ? { ms: e.ms } : {}), ...(said ? { say: said } : {}), ...(e.exec ? { exec: e.exec } : {}), ...(Array.isArray(e.images) && e.images.length ? { images: e.images } : {}) })
      if ((r.approvals || []).length) r.approvals = r.approvals.filter(a => !(a.name === e.name && JSON.stringify(a.args) === JSON.stringify(e.args)))
      owned.delete('approvals')
      if (by) continue
      if (e.name === 'update_plan' && e.ok !== false) { r.plan = normalizePlan(e.args?.items); r.planSource = 'model' }
      const tr = own('trace')
      const target = stepTarget({ args: e.args || {} })
      let ti = -1
      for (let k = 0; k < tr.length; k++) {
        const candidate = tr[k]
        if (candidate.kind !== 'tool' || candidate.name !== e.name || candidate.state !== 'active') continue
        if (ti < 0) ti = k
        if (target && candidate.target?.slice(0, 80) === target) { ti = k; break }
      }
      const item = { kind: 'tool', name: e.name, toolKind: toolKind(e.name), target: target || (ti >= 0 ? tr[ti].target : ''),
                     state: e.ok === false ? 'error' : 'ok', result: String(e.result || '').slice(0, 300) }
      if (ti >= 0) tr[ti] = item; else tr.push(item)
      if (tr.length > TRACE_MAX) tr.splice(0, tr.length - TRACE_MAX)
      if (r.planSource === 'intent' && e.ok !== false && WRITE_NAMES.has(e.name)) r.plan = advanceIntentPlan(r.plan, r.plan.length - 2)
    } else if (e.type === 'approval') {
      r.activity = null
      if (!r.approvals.some(a => a.id === e.id)) own('approvals').push({ id: e.id, ...(e.agent ? { agent: e.agent } : {}), state: 'pending', error: null, name: e.name, args: e.args || {}, preview: e.preview || '', reason: e.reason || '', card: e.card || null })
    } else if (e.type === 'context') {
      // NEW-119: desglose por capa (solo cifras; suman `used`) para el inspector
      r.context = { used: e.used, num_ctx: e.num_ctx, free: e.free, reserve: e.reserve, layers: Array.isArray(e.layers) ? e.layers.map(l => ({ name: String(l.name || ''), tokens: Number(l.tokens) || 0, trimmed: !!l.trimmed })) : [] }
    } else if (e.type === 'compacted') {
      const c = r.compaction || { n: 0, limit: false, facts: false }
      r.compaction = { ...c, n: c.n + 1, facts: c.facts || !!e.facts, summarized: e.summarized ?? c.summarized }
    } else if (e.type === 'compaction_limit') {
      r.compaction = { ...(r.compaction || { n: 0, facts: false }), limit: true }
    } else if (e.type === 'warning') {
      own('warnings').push(e.text)
    } else if (e.type === 'claim_unverified') {
      if (!(r.claims || []).some(c => c.text === e.text)) own('claims').push({ kind: e.kind, text: e.text, obj: e.obj || null, retry: e.retry || '' })
    } else if (e.type === 'subagent_start') {                // ECO-07: tarjeta de subagente (solo metadatos; nunca la tarea ni el razonamiento del hijo)
      const card = { ...(e.child_id ? { childId: e.child_id, part: e.part, parts: e.parts || 2 } : {}), name: String(e.name || ''), state: 'running', tools: Array.isArray(e.tools) ? e.tools.slice(0, 12) : [], maxIter: e.max_iter || null, maxTokens: e.max_tokens || null, ms: null, tokens: null, stop: '' }
      const subs = own('subagents')
      const prev = e.child_id ? subs.findIndex(s => s.childId === e.child_id && s.name === card.name) : -1
      if (prev >= 0) subs[prev] = { ...card, retries: (subs[prev].retries || 0) + 1 }   // C3: reintento del mismo editor = misma tarjeta
      else subs.push(card)
    } else if (e.type === 'subagent_done') {
      const subs = own('subagents')
      let i = -1
      for (let k = subs.length - 1; k >= 0; k--) if (subs[k].name === e.name && subs[k].childId === e.child_id && subs[k].state === 'running') { i = k; break }
      const st = e.ok ? 'done' : (e.stop === 'cancelled' ? 'cancelled' : 'failed')
      const upd = { ...(i >= 0 ? subs[i] : { name: String(e.name || ''), tools: [], maxIter: null, maxTokens: null }), state: st, ms: e.ms ?? null, tokens: e.tokens ?? null, stop: String(e.stop || '') }
      if (i >= 0) subs[i] = upd; else subs.push(upd)
      if (e.budget_max != null || e.budget_max_tokens != null) {   // HAR-A07: presupuesto AGREGADO de la tarea (el último manda)
        r.subBudget = { used: Number(e.budget_used) || 0, max: e.budget_max ?? null, tokens: Number(e.budget_tokens) || 0, maxTokens: e.budget_max_tokens ?? null }
      }
    } else if (e.type === 'output_created') {
      r.outputs = addOutput(r.outputs, e)
    } else if (e.type === 'stopped') {
      r.stop = { reason: e.reason, detail: e.detail, resume: e.resume || null }
    } else if (e.type === 'context_received') {
      r.live = ''
    } else if (e.type === 'model_handoff_reverted' || (e.type === 'escalation_auto' && !e.from_level)) {
      own('warnings').push(`${e.from_model} → ${e.to_model}`)
    } else if (e.type === 'phase_route' && e.action === 'switch') {   // 17-dic: orquestación por fases (aviso neutro, sin texto traducible)
      own('warnings').push(`⇄ ${e.from_model} → ${e.to_model} · ${e.phase}`)
      r.phases = (r.phases || []).concat([{ phase: e.phase, from_model: e.from_model, to_model: e.to_model, reason: e.reason, round: e.round }]).slice(-12)
    } else if (e.type === 'escalation_auto') {
      own('warnings').push(`↑ ${e.from_model} → ${e.to_model} (${e.from_level} → ${e.to_level})`)   // 15.8b: aviso neutro, sin texto traducible
    } else if (e.type === 'power_suggested') {                    // 15-dic: más potencia del MISMO modelo (contexto/razonamiento)
      r.power = { model: e.model, from_level: e.from_level, to_level: e.to_level, reason: e.reason, num_ctx_from: e.num_ctx_from, num_ctx_to: e.num_ctx_to, think_from: e.think_from, think_to: e.think_to }
    } else if (e.type === 'install_suggested') {                 // 15-dic: propuesta de activar/instalar algo que no está activo (solo propone)
      r.install = { id: e.id, kind: e.kind, ref: e.ref, name: e.name, description: e.description, action: e.action, why: e.why || {},
                    needs_keys: e.needs_keys || [], domains: e.domains || [], network: e.network || '', origin: e.origin || '', warning: e.warning || '' }
    } else if (e.type === 'escalation_suggested') {
      r.escalation = { from_model: e.from_model, to_model: e.to_model, from_level: e.from_level, to_level: e.to_level, reason: e.reason }
    } else if (e.type === 'assistant') {
      r.say = e.calls > 0 ? String(e.text || '').slice(0, 600) : ''      // lo que dice antes de usar herramientas titula ese bloque de actividad
      if (e.calls > 0 && String(e.text || '').trim()) {     // texto previo a herramientas = narración: va a la traza, no a la respuesta
        const tr = own('trace')
        tr.push({ kind: 'narration', text: String(e.text).slice(0, 2000) })
        if (tr.length > TRACE_MAX) tr.splice(0, tr.length - TRACE_MAX)
      }
      r.text = e.text || r.text
      r.live = ''
      r.activity = null
    }
  }
  r.lastSeq = lastSeq
  if (typeof next === 'number') r.next = next
  return r
}

/** Resumen de herramientas usadas: { web: 2, files: 5 } — alimenta «Usado en esta sesión». */
export function toolCounts(steps) {
  const c = {}
  for (const s of steps || []) if (s.kind !== 'plan') c[s.kind] = (c[s.kind] || 0) + 1
  return c
}
