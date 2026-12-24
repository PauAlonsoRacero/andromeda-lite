/** rewind.js — CODE-07: «volver a este punto» (código, conversación o ambos). Lógica pura; el servidor hace el rewind de archivos y crea el punto previo. */
export function scopeOf(choice) {
  if (choice === 'code') return { code: true, chat: false }
  if (choice === 'chat') return { code: false, chat: true }
  if (choice === 'both') return { code: true, chat: true }
  return { code: false, chat: false }
}

/** Mensajes a conservar (antes del mensaje del usuario que lanzó el turno `cp`) y cola retirada. null si ese turno no está en la conversación. */
export function truncateAt(messages, cp) {
  const i = (messages || []).findIndex(m => m.role === 'assistant' && m.metadata?.agent_cp === cp)
  if (i < 0) return null
  let start = i
  while (start > 0 && messages[start - 1].role !== 'user') start--
  if (start > 0) start--                       // el mensaje del usuario de ese turno también se retira
  return { prefix: messages.slice(0, start), tail: messages.slice(start) }
}

export function planLines(plan) {
  const files = plan?.files || []
  return { restore: files.filter(f => f.action === 'restore').map(f => f.path), remove: files.filter(f => f.action === 'delete').map(f => f.path), conflicts: plan?.conflicts || [] }
}
export const needsConfirmForce = ({ status, data }) => status === 409 && (data?.conflicts || []).length > 0

// ── Cola de rehacer persistente (el servidor la guarda en disco; incógnito solo en memoria) ──
/** Lo que se guarda de una conversación: sin mensajes a medias ni vacíos (igual que al persistirla). */
export const persistible = (ms) => (ms || []).filter(m => !m.streaming && m.content)
/** Ancla de la conversación tras volver al punto: cuántos mensajes quedan y cuál es el último. */
export function anchorOf(prefix) {
  const p = persistible(prefix)
  return { count: p.length, last_id: p.length ? (p[p.length - 1].id ?? null) : null }
}
/** La cola solo se puede pegar si la conversación sigue EXACTAMENTE donde se dejó (no se escribió nada después). */
export function canRedo(messages, anchor) {
  if (!anchor || typeof anchor.count !== 'number') return false
  const p = persistible(messages)
  if (p.length !== anchor.count) return false
  return p.length ? (p[p.length - 1].id ?? null) === (anchor.last_id ?? null) : (anchor.last_id ?? null) === null
}
/** Cuerpo del PUT /api/code/rewind-queue/{conv}. Si no se retiró conversación (solo código) no lleva mensajes. */
export function queueBody({ cp, preCp = null, folderId = null, tail = [], anchor = null, incognito = false }) {
  const chat = Array.isArray(tail) && tail.length > 0
  return { cp, pre_cp: preCp ?? null, fid: folderId || null, chat, messages: chat ? tail : [], anchor: chat ? anchor : { count: 0, last_id: null }, incognito: !!incognito }
}
/** Lo que ofrece la interfaz al volver a cargar: null si no hay cola, es de otra carpeta o no queda nada que rehacer. Si la conversación siguió
 *  (o se recargó distinta) pero hay punto previo del código, se ofrece rehacer solo el código: los mensajes no se pegan sobre otra conversación. */
export function redoOffer(queue, folderId, messages) {
  if (!queue || typeof queue.cp !== 'number') return null
  if (queue.fid && folderId && queue.fid !== folderId) return null
  const chatOk = !!queue.chat && canRedo(messages, queue.anchor)
  if (!chatOk && queue.pre_cp == null) return null
  return { pre_cp: queue.pre_cp ?? null, chat: chatOk, cp: queue.cp }
}

// ── CC-03: alcance exacto del rebobinado (lo que NO se puede deshacer, dicho en el menú) ──
const KIND_ORDER = ['created', 'modified', 'deleted', 'background', 'unscanned']
/** Efectos no reversibles del plan (comandos de shell que cambiaron archivos fuera del historial), agrupados por tipo y sin repetir. */
export function irreversibleLines(plan) {
  const seen = new Set(), out = []
  for (const i of plan?.irreversible || []) {
    const k = `${i.kind}\u0000${i.path}`
    if (seen.has(k)) continue
    seen.add(k); out.push({ kind: i.kind, path: i.path || '', cp: i.cp })
  }
  out.sort((a, b) => KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind) || a.path.localeCompare(b.path))
  return out
}
/** ¿Hay que avisar de que volver NO deshará todo lo que hizo el agente? */
export const hasIrreversible = (plan) => irreversibleLines(plan).length > 0
/** Claves de los textos del alcance (la interfaz las traduce): lo registrado, lo no reversible y el tope de puntos. */
export function coverageKeys(plan) {
  const c = plan?.coverage
  if (!c) return { recorded: [], notReversible: [], keep: null }
  return { recorded: c.recorded || [], notReversible: (c.not_reversible || []).map(k => 'pmn.rw_nr_' + k), keep: c.keep_checkpoints ?? null }
}

// ── CC-04: «resumir desde/hasta aquí» (lógica pura; el servidor resume, archiva el original y reinyecta las reglas) ──
/** Cuerpo de POST /api/cc/context/summarize-range. mode: 'from' | 'upto'. `index` = posición del mensaje elegido. */
export function summaryRequestBody({ messages, mode, index, focus = '', convId = '', projectId = null, model = '', incognito = false }) {
  const ms = (messages || []).filter(m => !m.streaming && m.content).map(m => ({ role: m.role, content: m.content }))
  return { messages: ms, mode, index, focus: String(focus || '').slice(0, 300), conv_id: convId, project_id: projectId, model, incognito: !!incognito }
}
/** Conversación tras el resumen: prefijo y sufijo LITERALES (los objetos originales), marcador visible y reglas reinyectadas. null si la respuesta no cuadra. */
export function applyPartialSummary(messages, resp) {
  const r = resp?.range
  if (!Array.isArray(r) || r.length !== 2 || !resp.marker) return null
  const [a, b] = r
  if (a < 0 || b >= (messages || []).length) return null
  const marker = { ...resp.marker, id: `psum-${resp.archive_id || a}`, partial_summary: true }
  const rules = resp.rules_message ? [{ ...resp.rules_message, id: `psum-rules-${resp.archive_id || a}` }] : []
  return [...messages.slice(0, a), marker, ...rules, ...messages.slice(b + 1)]
}
/** Texto corto del marcador: tramo resumido y contexto liberado (estimado). */
export function summaryMarkerInfo(resp) {
  return { from: (resp?.range?.[0] ?? 0) + 1, to: (resp?.range?.[1] ?? 0) + 1, freed: Math.max(0, resp?.freed_tokens || 0), archiveId: resp?.archive_id || null }
}
