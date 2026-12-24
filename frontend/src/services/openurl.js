/** openurl.js — abre un enlace en el NAVEGADOR PREDETERMINADO del usuario (no dentro de la app).
 *  Andromeda corre en el equipo del usuario: el backend llama a webbrowser.open. Si no responde, window.open. */
export function safeHttp(url) {
  try { const u = new URL(String(url)); return (u.protocol === 'http:' || u.protocol === 'https:') ? u.href : null } catch { return null }
}
export function searchUrl(query) {
  const q = String(query || '').trim()
  return q ? `https://duckduckgo.com/?q=${encodeURIComponent(q)}` : null
}
// Solo la indisponibilidad del backend (no existe la ruta, error del servidor o puerta de enlace) permite abrir desde el navegador.
const BACKEND_NO_DISPONIBLE = (status) => status === 404 || status === 408 || status >= 500

// Sin `noopener` en las opciones (devolvería siempre null y no se sabría si se abrió); se corta el vínculo con `opener` después.
function abrirVentana(u) {
  const w = window.open(u, '_blank')
  if (w) { try { w.opener = null } catch { /* origen distinto: ya está aislado */ } }
  return w
}
export async function openExternal(url, { fetchImpl, openImpl } = {}) {
  const href = safeHttp(url)
  if (!href) return false
  const f = fetchImpl || (typeof fetch === 'function' ? fetch : null)
  try {
    if (f) {
      const r = await f('/api/system/open-url', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ url: href }) })
      if (r && r.ok) { const d = await r.json().catch(() => ({})); if (d.opened !== false) return true }
      else if (r && !BACKEND_NO_DISPONIBLE(r.status)) return false     // N41-002: 400/401/403/409… = el backend DECIDIÓ que no: sin fallback
    }
  } catch { /* sin backend: se abre desde el navegador */ }
  const o = openImpl || (typeof window !== 'undefined' ? abrirVentana : null)
  try { return !!o && o(href) !== null } catch { return false }   // `null` = popup bloqueado: no es éxito
}
