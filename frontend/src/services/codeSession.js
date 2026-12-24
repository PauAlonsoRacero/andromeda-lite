// codeSession.js — lo que una sesión de Andromeda Code le recuerda al agente en el turno siguiente. Puro (node --test).
// Antes solo viajaban 8 mensajes de 2.000 caracteres y nada de lo que el agente había hecho: en cada turno empezaba de cero.
import { stepTarget } from './agentRun.js'

export const HIST_MAX = 20, MSG_MAX = 8000, TOTAL_MAX = 40000, WORK_MAX = 40

/** Mensajes anteriores [{role, content}], del más antiguo al más nuevo; si no caben todos se quitan los más viejos. */
export function codeHistory(messages, prompt = '', compacted = null) {
  const ok = (messages || []).filter(m => m && !m.streaming && !m.error && m.content && m.role)
  const cut = compacted ? ok.findIndex(m => m.id === compacted.lastId) : -1
  if (cut >= 0) return [...compacted.messages, ...codeHistory(ok.slice(cut + 1), prompt)]          // /compact: el resumen sustituye a lo anterior
  if (ok.length && ok.at(-1).role === 'user' && ok.at(-1).content === prompt) ok.pop()
  const out = []
  let total = 0
  for (const m of ok.slice(-HIST_MAX).reverse()) {
    const content = String(m.content).slice(0, MSG_MAX)
    if (total + content.length > TOTAL_MAX) break
    total += content.length
    out.unshift({ role: m.role, content })
  }
  return out
}

/** Acciones de los turnos anteriores: herramienta, destino y si salió bien. Nunca el contenido ni la salida. */
export function sessionWork(messages) {
  return (messages || []).flatMap(m => m?.metadata?.agent_steps || [])
    .filter(s => s?.name && s.kind !== 'plan' && s.kind !== 'marker')
    .slice(-WORK_MAX)
    .map(s => ({ tool: s.name, target: String(stepTarget(s) || '').slice(0, 160), ok: s.ok !== false }))
}

/** Conversación entera (sin recortar a los últimos turnos) para resumirla, y el último mensaje que cubre. */
export function toCompact(messages, compacted = null) {
  const ok = (messages || []).filter(m => m && !m.streaming && !m.error && m.content && m.role)
  const cut = compacted ? ok.findIndex(m => m.id === compacted.lastId) : -1
  const rest = ok.slice(cut + 1).map(m => ({ role: m.role, content: String(m.content).slice(0, 20000) }))
  return { messages: [...(cut >= 0 ? compacted.messages : []), ...rest].slice(-400), lastId: ok.at(-1)?.id || null }
}

const KEY = 'andromeda_code_compact', KEEP = 30
const readAll = (st) => { try { const v = JSON.parse(st.getItem(KEY) || '{}'); return v && typeof v === 'object' ? v : {} } catch { return {} } }
export const compactOf = (conv, st = globalThis.localStorage) => { const c = readAll(st)[conv]; return c?.lastId && Array.isArray(c.messages) ? c : null }
export function saveCompact(conv, value, st = globalThis.localStorage) {
  const all = Object.entries({ ...readAll(st), [conv]: value })
  try { st.setItem(KEY, JSON.stringify(Object.fromEntries(all.slice(-KEEP)))) } catch { /* sin almacenamiento: se seguirá enviando el historial normal */ }
}
