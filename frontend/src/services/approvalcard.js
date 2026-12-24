/** approvalcard.js — CODE-05: filas de la tarjeta de aprobación (destino y argumentos exactos, sin recortar) y cuerpo de la respuesta.
 * NEW-42: un compromiso con terceros muestra primero clase, destinatarios, importe y texto exacto. */
import { commitRows } from './policyrules.js'
const RISKS = ['read', 'network', 'modify', 'destructive', 'execute']
export const riskKey = (r) => (r === 'commitment' ? 'commit.risk' : 'ag.risk_' + (RISKS.includes(r) ? r : 'modify'))
export const shortFp = (fp) => String(fp || '').slice(0, 8)

/** Filas a mostrar. Los valores van COMPLETOS (la interfaz los muestra con desplazamiento, no con «…»). */
export function cardRows(card) {
  if (!card) return []
  const rows = card.commitment ? commitRows(card.commitment) : []
  const d = card.destination || {}
  if (d.source) rows.push({ id: 'source', label: 'ag.card_source', value: d.source })
  rows.push({ id: 'dest', label: d.kind === 'network' ? 'ag.card_url' : d.kind === 'command' ? 'ag.card_command' : 'ag.card_dest', value: d.value || '', warn: d.inside_workspace === false })
  if (d.kind === 'network' && d.host) rows.push({ id: 'host', label: 'ag.card_host', value: d.host })
  if (card.command && card.command !== d.value) rows.push({ id: 'command', label: 'ag.card_command', value: card.command })
  for (const [k, v] of Object.entries(card.args || {})) {
    if (k === 'command' && card.command) continue
    if (card.diff && ['path', 'content', 'find', 'replace', 'patch'].includes(k)) continue       // ya están, completos, en el destino y el diff
    rows.push({ id: 'arg:' + k, label: null, key: k, value: typeof v === 'string' ? v : JSON.stringify(v) })
  }
  return rows
}

/** Cuerpo de POST /api/agent/jobs/{id}/approve. Lo desconocido nunca aprueba. */
export function approvalBody(id, choice, note = '') {
  if (choice === 'once') return { id, allow: true, scope: 'once' }
  if (choice === 'session') return { id, allow: true, scope: 'session' }
  const n = String(note || '').trim()
  return n && choice === 'deny' ? { id, allow: false, note: n } : { id, allow: false }
}

/** «Permitir en esta sesión» solo para un destino dentro del proyecto y con tarjeta (fuera del proyecto se decide cada vez). */
export const canSession = (card) => !!card && card.destination?.inside_workspace !== false && card.kind !== 'network' && card.kind !== 'commitment' && !card.commitment
