'use strict'
// Cliente mínimo del backend local. Siempre con el token de sesión; sin él ni se intenta.

async function request(rt, route, { method = 'GET', body, timeoutMs = 120000, fetchImpl = fetch } = {}) {
  if (!rt || !rt.token) throw new Error('Sin token de sesión: no se envía nada.')
  const ctl = new AbortController()
  const timer = setTimeout(() => ctl.abort(), timeoutMs)
  try {
    const r = await fetchImpl(rt.url + route, {
      method, signal: ctl.signal,
      headers: { 'X-Andromeda-Token': rt.token, ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    })
    const data = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(data.message || data.detail || data.error || `HTTP ${r.status}`)
    return data
  } catch (e) {
    if (e.name === 'AbortError') throw new Error('Andromeda tardó demasiado en responder.')
    throw e
  } finally { clearTimeout(timer) }
}

async function ask(rt, prompt, opts = {}) {
  const d = await request(rt, '/api/chat', { method: 'POST', body: { prompt, stream: false, parallel_policy: 'max1' }, ...opts })
  if (d.error) throw new Error(d.message || String(d.error))
  return String(d.response || '')
}

const health = (rt, opts) => request(rt, '/api/health', opts)

module.exports = { ask, health, request }
