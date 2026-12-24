/**
 * coordinator.js — PMN-011/012: lógica PURA del modo «Coordinar proyecto» y del tablero Overview (sin DOM ni Solid: se prueba con node --test).
 * El tablero lo deriva el backend de TaskRepository + RunStore; aquí solo se ordena, se etiqueta y se convierte la «siguiente acción»
 * en una petición. Regla de seguridad: NINGUNA acción de aprobación de herramientas se ejecuta desde aquí: `open_approval` solo navega
 * a la tarjeta de aprobación real (la que ve la persona con el payload exacto).
 */
export const GROUP_ORDER = ['waiting', 'ready_review', 'working', 'queued', 'pending', 'partial', 'failed', 'done']

const GROUP_KEY = {
  pending: 'pmn.coord.g_pending', queued: 'pmn.coord.g_queued', working: 'pmn.coord.g_working', waiting: 'pmn.coord.g_waiting',
  ready_review: 'pmn.coord.g_ready', failed: 'pmn.coord.g_failed', partial: 'pmn.coord.g_partial', done: 'pmn.coord.g_done',
}
const BLOCK_KEY = {
  accept_proposal: 'pmn.coord.b_accept_proposal', accept_result: 'pmn.coord.b_accept_result', verify_result: 'pmn.coord.b_verify',
  integrate: 'pmn.coord.b_integrate', approval: 'pmn.coord.b_approval', reconcile: 'pmn.coord.b_reconcile', data: 'pmn.coord.b_data',
  deps: 'pmn.coord.b_deps', slot: 'pmn.coord.b_slot', resources: 'pmn.coord.b_resources',
}

export const groupKey = g => GROUP_KEY[g] || 'pmn.coord.g_partial'
export const blockKey = k => BLOCK_KEY[k] || 'pmn.coord.b_data'

/** Grupos no vacíos, en el orden de atención (lo que espera a la persona primero). */
export function visibleGroups(board) {
  const gs = (board && board.groups) || {}
  return GROUP_ORDER.filter(g => Array.isArray(gs[g]) && gs[g].length).map(g => ({ group: g, key: groupKey(g), cards: gs[g] }))
}

/** El número del tablero debe coincidir con la suma de las tarjetas (comprobación barata en la UI/tests). */
export function countsMatch(board) {
  const c = (board && board.counts) || {}
  const total = Object.values(c).reduce((a, b) => a + Number(b || 0), 0)
  return total === Number((board && board.total) || 0)
}

/** Las tres banderas se muestran SEPARADAS: producido ≠ verificado ≠ aceptado. «Terminado» solo en el grupo done. */
export function flags(card) {
  return [
    { id: 'produced', key: 'pmn.coord.produced', on: !!card.produced },
    { id: 'verified', key: 'pmn.coord.verified', on: !!card.verified },
    { id: 'accepted', key: 'pmn.coord.accepted', on: !!card.accepted },
  ]
}

export function costLabel(cost) {
  if (!cost || !cost.known) return null            // null → «coste desconocido» (nunca se inventa)
  return `${Number(cost.prompt_tokens || 0) + Number(cost.completion_tokens || 0)} tok`
}

/** Acción de «Esperando por ti» → petición HTTP, o navegación. open_approval NUNCA genera una petición de aprobar. */
export function actionRequest(pid, action) {
  if (!action || !action.type) return null
  const base = `/api/coordinator/tasks/${encodeURIComponent(action.task_id || '')}`
  switch (action.type) {
    case 'accept_proposal': return { method: 'POST', url: `${base}/accept-proposal`, body: {} }
    case 'reject_proposal': return { method: 'POST', url: `${base}/reject-proposal`, body: {} }
    case 'accept_result': return { method: 'POST', url: `${base}/accept-result`, body: {} }
    case 'integrate': return { method: 'POST', url: `${base}/integrate`, body: {} }
    case 'open_approval': return { navigate: { run_id: action.run_id, approval_id: action.approval_id, tool: action.tool } }
    default: return null                             // verify / reconcile / provide_data piden un diálogo propio con la decisión explícita
  }
}

export const isApprovalRequest = req => !!req && !!req.url && /approv/i.test(req.url) && !/accept-proposal|accept-result/.test(req.url)

/** Mensaje de la bandeja → texto de resultado para mostrar. */
export function inboxOutcome(r) {
  if (!r) return null
  if (r.duplicate) return { key: 'pmn.coord.duplicate', task_id: r.task_id }
  if (r.kind === 'answer_here') return { key: 'pmn.coord.answer_here', task_id: null }
  if (r.kind === 'continue_thread') return { key: 'pmn.coord.continued', task_id: r.task_id }
  return { key: 'pmn.coord.proposed', task_id: r.task_id }
}
