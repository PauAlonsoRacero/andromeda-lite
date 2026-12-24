/**
 * announce.js — PMN-028: anuncios para lectores de pantalla por HITOS RESUMIDOS, nunca por token.
 * Puro (sin DOM ni Solid): `runMilestones(prev, next)` compara dos fotos de la ejecución del agente y devuelve 0..n anuncios;
 * el texto que se genera (tokens) NO se mira nunca, así que no puede producir avalancha de lectura. El detalle se consulta a petición
 * (la tarjeta, los pasos desplegables). `createAnnouncer` limita la cadencia de lo «polite» (gana lo último) y deja pasar lo urgente.
 * Los mensajes son CLAVES i18n con variables; `format(t(key), vars)` los compone en la interfaz.
 */
export const MIN_GAP_MS = 2500
export const STEP_EVERY = 5
export const MAX_ACTION_CHARS = 300

export const format = (text, vars = {}) => String(text).replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m))

/** Acción EXACTA de una aprobación para anunciarla: herramienta + destino/comando. Largo → se corta y se avisa (la tarjeta lo muestra entero). */
export function approvalAction(a) {
  const card = a?.card || {}
  const what = card.command || card.destination?.value || ''
  const name = String(a?.name || card.kind || '').trim()
  let txt = [name, what].filter(Boolean).join(': ')
  let truncated = false
  if (txt.length > MAX_ACTION_CHARS) { txt = txt.slice(0, MAX_ACTION_CHARS); truncated = true }
  return { text: txt, truncated }
}

const TERMINAL = { done: 'pmn.sr_run_done', error: 'pmn.sr_run_error', cancelled: 'pmn.sr_run_cancelled', stopped: 'pmn.sr_run_cancelled' }

/** prev/next: {status, steps[], approvals[]}. Devuelve [{level:'polite'|'assertive', key, vars, final?}]. */
export function runMilestones(prev, next) {
  const p = prev || {}, n = next || {}
  const out = []
  const ids = new Set((p.approvals || []).map((a) => a.id))
  for (const a of n.approvals || []) {
    if (ids.has(a.id)) continue
    const { text, truncated } = approvalAction(a)
    out.push({ level: 'assertive', key: truncated ? 'pmn.sr_approval_long' : 'pmn.sr_approval', vars: { action: text } })
  }
  if (n.status !== p.status) {
    if (n.status === 'running' && (p.status === 'starting' || !p.status || p.status === 'idle')) out.push({ level: 'polite', key: 'pmn.sr_run_started', vars: {} })
    else if (TERMINAL[n.status]) out.push({ level: n.status === 'error' ? 'assertive' : 'polite', key: TERMINAL[n.status], vars: { n: (n.steps || []).length }, final: true })
  }
  const before = Math.floor((p.steps || []).length / STEP_EVERY), after = Math.floor((n.steps || []).length / STEP_EVERY)
  if (after > before && n.status === 'running') out.push({ level: 'polite', key: 'pmn.sr_progress', vars: { n: (n.steps || []).length } })
  if ((p.approvals || []).length && !(n.approvals || []).length && n.status !== 'waiting_approval') out.push({ level: 'polite', key: 'pmn.sr_approval_resolved', vars: {} })
  return out
}

/** Cadencia: lo urgente y lo final pasan al momento; lo demás respeta MIN_GAP_MS y, si llegan varios, gana el último. */
export function createAnnouncer({ now = () => Date.now(), minGapMs = MIN_GAP_MS } = {}) {
  let last = -Infinity, pending = null
  return {
    push(item) {
      if (item.level === 'assertive' || item.final) { pending = null; if (item.level !== 'assertive') last = now(); return [item] }
      if (now() - last >= minGapMs) { last = now(); pending = null; return [item] }
      pending = item
      return []
    },
    flush() {
      if (pending && now() - last >= minGapMs) { const it = pending; pending = null; last = now(); return [it] }
      return []
    },
    get pending() { return pending },
  }
}

/** Bus mínimo para que cualquier componente anuncie un hito suelto sin montar su propia región `aria-live`. */
const listeners = new Set()
export const onAnnounce = (fn) => { listeners.add(fn); return () => listeners.delete(fn) }
export const announce = (key, vars = {}, level = 'polite') => listeners.forEach((fn) => fn({ level, key, vars }))

/**
 * Tras resolver una tarjeta de aprobación (no modal) el foco no debe quedar en <body>: vuelve a donde estaba antes de que apareciera
 * o, si ya no existe, al destino de reserva. Puro: recibe lo observado y devuelve el elemento a enfocar o null.
 */
export function focusAfterApproval({ origin, active, body, fallback }) {
  const lost = !active || active === body || active.isConnected === false
  if (!lost) return null
  if (origin && origin.isConnected !== false && typeof origin.focus === 'function') return origin
  return fallback && typeof fallback.focus === 'function' ? fallback : null
}
