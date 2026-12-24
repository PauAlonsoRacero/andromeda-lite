/** browserview.js — PANE-03 fase 1: lógica pura del visor (viewport, normalización de la dirección, clave del motivo). */
export const VIEWPORTS = { fit: null, mobile: { w: 390, h: 760 }, tablet: { w: 820, h: 1000 } }
export const REASON_KEYS = ['url_invalid', 'scheme', 'credentials', 'unresolved', 'andromeda', 'private_network']

/** «localhost:5173» → «http://localhost:5173/»; solo http/https; null si no es una dirección usable. */
export function normalizeUrl(raw) {
  let s = String(raw || '').trim()
  if (!s || s.length > 2000) return null
  if (/^(localhost|127\.0\.0\.1|\[::1\])(:|\/|$)/i.test(s)) s = 'http://' + s
  else if (!/^[a-z][a-z0-9+.-]*:/i.test(s)) s = 'https://' + s
  try { const u = new URL(s); return (u.protocol === 'http:' || u.protocol === 'https:') ? u.href : null } catch { return null }
}
export const isLocalDev = (href) => { try { const u = new URL(href); return ['localhost', '127.0.0.1', '[::1]'].includes(u.hostname) && !!u.port } catch { return false } }
export const reasonKey = (r) => 'pane.br_reason_' + (REASON_KEYS.includes(r) ? r : 'url_invalid')

// ── UI-B ──
export const VIEWPORTS_UI = ['fit', 'mobile', 'tablet', 'desktop']
VIEWPORTS.desktop = { w: 1280, h: 800 }

/** Historial del visor: {list, i}. Ir a una dirección corta el «adelante». */
export const histPush = (h, url) => (h.list[h.i] === url ? h : { list: [...h.list.slice(0, h.i + 1), url].slice(-50), i: Math.min(h.i + 1, 49) })
export const histMove = (h, d) => ({ ...h, i: Math.max(0, Math.min(h.list.length - 1, h.i + d)) })
export const canMove = (h, d) => (d < 0 ? h.i > 0 : h.i < h.list.length - 1)

/** Servidores locales detectados en los procesos en segundo plano vivos (los lanza el agente: `npm run dev`…). */
export function localServers(procs) {
  const seen = new Set(); const out = []
  for (const p of procs || []) {
    const port = Number(p?.port)
    if (!p?.alive || !Number.isInteger(port) || port < 1 || port > 65535 || seen.has(port)) continue
    seen.add(port); out.push({ url: `http://localhost:${port}/`, port, command: String(p.command || '') })
  }
  return out
}

/** Por qué no se pinta dentro (respuesta de /api/browser/check): external | frame_denied | down | null (se puede enmarcar). */
export function frameNotice(chk) {
  if (!chk || !chk.allowed) return null
  if (chk.embed === false || chk.frame === 'external') return 'external'
  if (chk.reachable === false) return 'down'
  return chk.frame === 'frame_denied' ? 'frame_denied' : null
}
