// NEW-05: puente entre la interfaz de un servidor MCP (iframe aislado, origen opaco) y el backend.
// Solo acepta mensajes del propio iframe (emisor exacto y origen "null"), JSON-RPC 2.0 pequeño y métodos permitidos.
// Ninguna clave ni función nativa se expone: `tools/call` se reenvía al backend, que vuelve a autorizar.

export const MAX_MSG = 64 * 1024
export const ALLOWED = ['ui/initialize', 'tools/call']

export function checkMessage(ev, frameWindow) {
  if (!ev || !frameWindow || ev.source !== frameWindow) return { ok: false, why: 'source' }
  if (ev.origin !== 'null') return { ok: false, why: 'origin' }            // sin allow-same-origin el origen es opaco
  const m = ev.data
  if (!m || typeof m !== 'object' || m.jsonrpc !== '2.0' || typeof m.method !== 'string') return { ok: false, why: 'shape' }
  let size = 0
  try { size = JSON.stringify(m).length } catch { return { ok: false, why: 'shape' } }
  if (size > MAX_MSG) return { ok: false, why: 'size' }
  if (!ALLOWED.includes(m.method)) return { ok: false, why: 'method', id: m.id }
  if (m.method === 'tools/call') {
    const p = m.params
    if (!p || typeof p.name !== 'string' || !p.name || (p.arguments != null && (typeof p.arguments !== 'object' || Array.isArray(p.arguments))))
      return { ok: false, why: 'params', id: m.id }
  }
  return { ok: true, msg: m }
}

// Respuesta JSON-RPC: nunca lleva datos del anfitrión más allá de lo necesario.
export function reply(id, result, error) {
  return error ? { jsonrpc: '2.0', id, error } : { jsonrpc: '2.0', id, result }
}

export function hostContext(theme) {
  return { protocolVersion: '2025-11-25', hostInfo: { name: 'andromeda' }, hostContext: { theme: theme === 'light' ? 'light' : 'dark' } }
}

// Traduce un mensaje validado a la llamada del backend (o a una respuesta local).
export async function handle(msg, session, post) {
  if (msg.method === 'ui/initialize') return reply(msg.id, hostContext())
  const p = msg.params
  try {
    const r = await post(`/api/mcp/apps/${encodeURIComponent(session.id)}/call`,
      { project_id: session.project_id || '', server_id: session.server_id, tool: p.name, arguments: p.arguments || {} })
    return reply(msg.id, { content: [{ type: 'text', text: String(r.text || '') }], isError: !!r.is_error })
  } catch (e) {
    const d = e?.response?.data || {}
    return reply(msg.id, null, { code: -32000, message: d.error_key || (d.needs_approval ? 'needs_approval' : 'error') })
  }
}
