// P60: actividad y progreso HONESTO sobre RunEvent v1 (backend/app/core/runs). Funciones puras, sin temporizadores.
// · El estado se deriva SOLO de eventos (mismo reducer que core/runs/transport.py): un texto del modelo que diga
//   «hecho» no completa ningún paso; solo task.updated(status=completed) o tool.finished(ok) lo hacen.
// · Fracción solo cuando hay unidades verificadas (done/total contados por eventos); si no, indicador indeterminado.
// · Esperar permiso, trabajar, error y cancelación son estados distintos y explícitos.

export const emptyState = (runId = '') => ({ run_id: runId, last_seq: 0, status: 'pending', phase: null, text: '', tasks: {}, tools: {},
  approvals: {}, artifacts: {}, usage: {}, error: null, final: null, gaps: [], started_at: null, ended_at: null, order: [] })

export function reduce(state, ev) {
  if (ev.seq <= state.last_seq) return state                       // duplicado
  const s = { ...state, tasks: { ...state.tasks }, tools: { ...state.tools }, approvals: { ...state.approvals },
    artifacts: { ...state.artifacts }, usage: { ...state.usage }, gaps: [...state.gaps], order: state.order }
  if (ev.seq !== state.last_seq + 1) s.gaps.push([state.last_seq + 1, ev.seq - 1])
  const p = ev.payload || {}
  s.last_seq = ev.seq; s.run_id = ev.run_id
  switch (ev.type) {
    case 'run.started': s.status = 'running'; s.started_at = ev.timestamp ?? null; break
    case 'phase.changed': s.phase = p.phase; break
    case 'message.delta': s.text += p.text; break
    case 'task.updated':
      if (!s.tasks[p.task_id]) s.order = [...s.order, p.task_id]
      s.tasks[p.task_id] = { ...(s.tasks[p.task_id] || {}), ...p, at: ev.timestamp ?? null }; break
    case 'tool.started': s.tools[p.call_id] = { ...p, done: false, started: ev.timestamp ?? null }; break
    case 'tool.finished': s.tools[p.call_id] = { ...(s.tools[p.call_id] || {}), ...p, done: true, ended: ev.timestamp ?? null }; break
    case 'approval.required': s.approvals[p.approval_id] = p; s.status = 'waiting_approval'; break
    case 'artifact.ready': s.artifacts[p.artifact_id] = p; break
    case 'usage.updated': Object.assign(s.usage, p); break
    case 'run.completed': s.status = 'completed'; s.final = p; s.ended_at = ev.timestamp ?? null; break
    case 'run.failed': s.status = 'failed'; s.error = p; s.ended_at = ev.timestamp ?? null; break
    case 'run.cancelled': s.status = 'cancelled'; s.final = p; s.ended_at = ev.timestamp ?? null; break
  }
  if (ev.type === 'tool.started' && state.status === 'waiting_approval') s.status = 'running'
  return s
}

export const replay = (events, base) => [...events].sort((a, b) => a.seq - b.seq).reduce(reduce, base || emptyState())

/** Tira de actividad: qué pasa AHORA. kind: 'indeterminate' | 'fraction' | 'waiting' | 'done' | 'error' | 'cancelled'. */
export function strip(s) {
  if (s.status === 'failed') return { kind: 'error', code: s.error?.code || 'internal', message: s.error?.message || '', retry: s.error?.retryable !== false }
  if (s.status === 'cancelled') return { kind: 'cancelled', effects: s.final?.effects || [] }
  if (s.status === 'completed') return { kind: 'done' }
  if (s.status === 'waiting_approval') {
    const pend = Object.values(s.approvals)
    return { kind: 'waiting', action: pend[pend.length - 1]?.action || '' }
  }
  const tareas = s.order.map(id => s.tasks[id])
  const verificadas = tareas.filter(t => t.total != null)
  const activa = tareas.find(t => t.status === 'in_progress')
  if (activa && typeof activa.done === 'number' && typeof activa.total === 'number' && activa.total > 0)
    return { kind: 'fraction', done: activa.done, total: activa.total, label: activa.title || '' }
  if (!verificadas.length && tareas.length) {
    const hechas = tareas.filter(t => t.status === 'completed').length
    return { kind: 'indeterminate', label: activa?.title || s.phase || '', steps_done: hechas, steps_total: tareas.length }
  }
  return { kind: 'indeterminate', label: s.phase || '' }
}

/** Lista de tareas: solo estados que llegaron por eventos. */
export const checklist = (s) => s.order.map(id => ({ id, title: s.tasks[id].title || id, status: s.tasks[id].status,
  attempt: s.tasks[id].attempt || 1 }))

/** Cronología: herramientas y tareas en orden, con duración OBSERVADA (no estimada). */
export function timeline(s) {
  const out = Object.entries(s.tools).map(([id, t]) => ({ id, kind: 'tool', title: t.tool, state: !t.done ? 'active' : (t.ok ? 'ok' : 'failed'),
    ms: t.done && typeof t.ms === 'number' ? t.ms : (t.done && t.started != null && t.ended != null ? Math.round((t.ended - t.started) * 1000) : null),
    error: t.error_code || null }))
  for (const a of Object.values(s.approvals)) out.push({ id: a.approval_id, kind: 'approval', title: a.action, state: s.status === 'waiting_approval' ? 'waiting' : 'resolved', ms: null })
  return out
}

/** Anuncio para lectores de pantalla: cambia con el ESTADO, no con cada token (sin ruido). */
export function announce(s) {
  const k = strip(s)
  if (k.kind === 'fraction') return `${k.label} ${k.done}/${k.total}`
  if (k.kind === 'indeterminate') return k.label || 'working'
  return k.kind
}
