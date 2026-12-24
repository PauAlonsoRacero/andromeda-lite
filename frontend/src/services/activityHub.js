// Progreso observado. El plan puede cambiar entre rondas, no es una estimación de tiempo.
const ended = new Set(['done', 'failed', 'cancelled'])
const phases = new Set(['understanding', 'planning', 'thinking', 'tool', 'writing', 'verifying'])

export function summarizeTurn(turn, run = {}) {
  const finished = ended.has(turn.state)
  const active = !finished && ['starting', 'running', 'waiting_approval'].includes(run.status)
  const approval = active && (run.status === 'waiting_approval' || run.approvals?.some(a => a.state === 'pending'))
  const plan = active ? run.plan || [] : []
  const completed = plan.filter(s => s.status === 'done' || s.status === 'completed').length
  const phase = approval ? 'approval' : active && phases.has(run.phase) ? run.phase : turn.state
  const current = plan.find(s => s.status === 'in_progress')
  return { phase, finished, completed, total: plan.length,
    step: !approval && !turn.privateChat ? current : null }
}

export function projectNames(storage) {
  try {
    const list = JSON.parse(storage.getItem('andromeda_projects') || '[]')
    return new Map(list.map(p => [p.id, p.name]))
  } catch { return new Map() }
}
