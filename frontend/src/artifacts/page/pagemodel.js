// pagemodel.js — ART2-023/029: modelo puro del visor de «página interactiva». El iframe NO es fiable: solo se aceptan mensajes con forma
// conocida, de ese iframe, con tamaños acotados. Sin allow-same-origin: la página no toca el panel, las cookies, el token ni /api.
export const PAGE_SANDBOX = 'allow-scripts'
export const PAGE_LIMITS = { name: 80, text: 1_000_000, height: 20000 }
const NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,60}\.(txt|csv|json|md)$/

export const pageUrl = (id, rev) => `/api/art2/${encodeURIComponent(id)}/page?r=${Number(rev) || 0}`

/** Valida un mensaje de la página. Devuelve el mensaje normalizado o null (se descarta en silencio). */
export function validarMensajePagina(m, declared = []) {
  if (!m || typeof m !== 'object' || Array.isArray(m) || m.andromeda !== 'page') return null
  if (m.type === 'ready') return { type: 'ready' }
  if (m.type === 'resize') {
    const h = Number(m.height)
    return Number.isFinite(h) ? { type: 'resize', height: Math.max(0, Math.min(PAGE_LIMITS.height, Math.round(h))) } : null
  }
  if (m.type === 'complete') {                         // 15-dic: LLM local (Andromeda.complete); el servidor exige que la página lo declare
    const id = Number(m.id)
    if (!Number.isInteger(id) || id < 1 || id > 1e9) return null
    const max = Math.max(16, Math.min(2048, Math.round(Number(m.max_tokens) || 512)))
    if (typeof m.prompt === 'string') return m.prompt.trim() && m.prompt.length <= 20000 ? { type: 'complete', id, prompt: m.prompt, max_tokens: max } : null
    if (!Array.isArray(m.messages) || !m.messages.length || m.messages.length > 20) return null
    const msgs = m.messages.map((x) => ({ role: x?.role, content: x?.content }))
    if (msgs.some((x) => !['user', 'assistant'].includes(x.role) || typeof x.content !== 'string')) return null
    if (msgs.reduce((n, x) => n + x.content.length, 0) > 20000) return null
    return { type: 'complete', id, messages: msgs, max_tokens: max }
  }
  if (m.type === 'download') {
    const name = String(m.name || '')
    if (!NAME.test(name) || !declared.includes(name) || typeof m.text !== 'string' || m.text.length > PAGE_LIMITS.text) return null
    return { type: 'download', name, text: m.text }
  }
  return null
}

/** Descarga mediada: el servidor vuelve a comprobar el nombre declarado, el tamaño y el puente de salida. */
export async function pedirDescarga(id, name, text, fetchFn = fetch) {
  const r = await fetchFn(`/api/art2/${encodeURIComponent(id)}/page/download`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name, text }) })
  if (!r.ok) throw new Error(`HTTP ${r.status}`)
  return r.blob()
}

/** 15-dic: petición mediada al LLM local para la página. Devuelve {text} o lanza con el motivo del servidor. */
export async function pedirComplecion(id, m, model = '', fetchFn = fetch) {
  const body = { max_tokens: m.max_tokens, model, ...(m.prompt !== undefined ? { prompt: m.prompt } : { messages: m.messages }) }
  const r = await fetchFn(`/api/art2/${encodeURIComponent(id)}/page/complete`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  const d = await r.json().catch(() => ({}))
  if (!r.ok) throw new Error(d?.detail || `HTTP ${r.status}`)
  return { text: String(d.text || '') }
}
