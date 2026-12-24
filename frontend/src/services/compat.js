/**
 * compat.js — PMN-031: sondas de compatibilidad del lado del navegador/webview (feature detection, sin presuponer APIs).
 * Cada función recibe `win`/`nav` por inyección y se prueba sin navegador. Estados cerrados: available | denied | unsupported | unknown.
 * NO prueba soporte en un SO real: describe lo que ESTE webview expone. Nada de secretos ni identificadores personales
 * (no se exporta el user-agent completo: solo motor y versión).
 */
export const STATUSES = ['available', 'denied', 'unsupported', 'unknown']
const f = (id, status, detail = '') => ({ id, status: STATUSES.includes(status) ? status : 'unknown', detail })

/** Motor INFERIDO del user-agent (WKWebView, WebView2, Chromium, Firefox). Es una inferencia: se marca como tal. */
export function rendererInfo(nav = globalThis.navigator) {
  const ua = String(nav?.userAgent || '')
  let m
  if ((m = /\bEdg\/([\d.]+)/.exec(ua)) && /Windows/.test(ua)) return { engine: 'WebView2/Edge', version: m[1], inferred: true }
  if ((m = /\bFirefox\/([\d.]+)/.exec(ua))) return { engine: 'Firefox', version: m[1], inferred: true }
  if ((m = /\bChrome\/([\d.]+)/.exec(ua))) return { engine: 'Chromium', version: m[1], inferred: true }
  if ((m = /\bVersion\/([\d.]+).*Safari/.exec(ua)) || (/AppleWebKit/.test(ua) && (m = /AppleWebKit\/([\d.]+)/.exec(ua)))) return { engine: /Mac/.test(ua) ? 'WKWebView/WebKit' : 'WebKit', version: m[1], inferred: true }
  return { engine: 'unknown', version: null, inferred: true }
}

const permStatus = (p) => (p === 'granted' ? 'available' : p === 'denied' ? 'denied' : 'unknown')

export function probeFeatures(win = globalThis) {
  const nav = win.navigator || {}
  const out = []
  out.push(f('notifications', typeof win.Notification === 'function' ? permStatus(win.Notification.permission) : 'unsupported',
    typeof win.Notification === 'function' && win.Notification.permission === 'default' ? 'sin pedir' : ''))
  out.push(f('clipboard_write', typeof nav.clipboard?.writeText === 'function' ? 'available' : 'unsupported'))
  out.push(f('clipboard_read', typeof nav.clipboard?.readText === 'function' ? 'unknown' : 'unsupported', 'el permiso se decide al usarlo'))
  out.push(f('ime_composition', typeof win.CompositionEvent === 'function' ? 'available' : 'unsupported'))
  out.push(f('match_media', typeof win.matchMedia === 'function' ? 'available' : 'unsupported'))
  let forced = 'unsupported'
  try { if (typeof win.matchMedia === 'function') forced = win.matchMedia('(forced-colors: active)').media === 'not all' ? 'unsupported' : 'available' } catch { forced = 'unknown' }
  out.push(f('forced_colors_query', forced))
  out.push(f('keyboard_layout_api', typeof nav.keyboard?.getLayoutMap === 'function' ? 'available' : 'unsupported'))
  out.push(f('resize_observer', typeof win.ResizeObserver === 'function' ? 'available' : 'unsupported'))
  let ls = 'unsupported'
  try { win.localStorage.setItem('__pmn_probe', '1'); win.localStorage.removeItem('__pmn_probe'); ls = 'available' } catch (e) { ls = win.localStorage ? 'denied' : 'unsupported' }
  out.push(f('local_storage', ls))
  return out
}

/** Familia del teclado deducida de dónde cae cada tecla física (qwerty / azerty / qwertz). Sin API → unsupported, no se adivina. */
export function layoutFamily(sample) {
  if (!sample) return 'unknown'
  if (sample.KeyQ === 'a' && sample.KeyW === 'z') return 'azerty'
  if (sample.KeyY === 'z' && sample.KeyZ === 'y') return 'qwertz'
  if (sample.KeyQ === 'q' && sample.KeyW === 'w' && sample.KeyY === 'y') return 'qwerty'
  return 'other'
}
export async function probeKeyboardLayout(nav = globalThis.navigator) {
  const kb = nav?.keyboard
  if (typeof kb?.getLayoutMap !== 'function') return { supported: false, family: 'unknown', language: nav?.language || '' }
  try {
    const map = await kb.getLayoutMap()
    const sample = {}
    for (const c of ['KeyQ', 'KeyW', 'KeyY', 'KeyZ', 'Backquote', 'Comma', 'Period', 'Slash', 'Semicolon']) sample[c] = map.get(c) ?? null
    return { supported: true, family: layoutFamily(sample), language: nav.language || '', sample }
  } catch {
    return { supported: false, family: 'unknown', language: nav?.language || '' }
  }
}

export async function collect(win = globalThis) {
  return { renderer: rendererInfo(win.navigator), features: probeFeatures(win), layout: await probeKeyboardLayout(win.navigator) }
}

const SECRET = /(sk-[A-Za-z0-9_-]{8,}|bearer\s+[A-Za-z0-9._-]{8,}|(?:api[_-]?key|token|secret|password)\s*[=:]\s*\S+)/gi
const HOME = /(\/Users\/[^/\s]+|\/home\/[^/\s]+|[A-Z]:\\Users\\[^\\\s]+)/gi
export const scrub = (s) => String(s).replace(HOME, '<usuario>').replace(SECRET, '[oculto]')

/** Texto exportable: parte del servidor (`GET /api/diagnostics/compat`) + parte del webview. Siempre saneado. */
export function reportText(server, client) {
  const L = [`Andromeda compat · app ${server?.app?.version || '?'}`]
  const rt = server?.runtime || {}
  L.push('runtime: ' + Object.entries(rt).map(([k, v]) => `${k}=${v}`).join(', '))
  L.push('renderer(servidor): ' + Object.entries(server?.renderer || {}).map(([k, v]) => `${k}=${v}`).join(', '))
  L.push('renderer(webview): ' + Object.entries(client?.renderer || {}).map(([k, v]) => `${k}=${v}`).join(', '))
  L.push('layout: ' + Object.entries(client?.layout || {}).filter(([k]) => k !== 'sample').map(([k, v]) => `${k}=${v}`).join(', '))
  for (const x of [...(server?.features || []), ...(client?.features || [])]) L.push(`[${x.status}] ${x.id}${x.detail ? ' ' + x.detail : ''}`)
  L.push(`real_os_validated=${server?.validated?.real_os === true}`)
  return scrub(L.join('\n'))
}
