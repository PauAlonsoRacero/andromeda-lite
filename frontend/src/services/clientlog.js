// clientlog.js — «caja negra» de la pantalla. Todo lo que pasa en la interfaz va a la consola de diagnóstico del servidor, junto a lo
// del backend, para poder reconstruir un fallo de principio a fin: clics, cambios de pantalla/tema/idioma/ajustes, peticiones (con su
// latencia y los fallos de red que el servidor nunca llega a ver), errores de JavaScript, tareas largas, conexión.
// Privacidad: NO se envía lo que el usuario escribe en cajas de texto (solo su longitud); las claves con token/secreto se omiten.
// Best effort: si falla el envío no pasa nada.
const QUEUE = []
let timer = null
let teardown = null
let generation = 0
const SECRET = /andromeda_session|token|secret|password|passwd|apikey|api_key|authorization|license|clave/i
const SKIP_URL = /\/api\/diagnostics/
const POLL = /\/api\/(agent\/(jobs|session)|chat\/jobs|session\/|events|system|hardware|health|progress|uistate|models\/(ollama|active|warm-status)|metrics\/query)/
const lastPoll = new Map()

function flush() {
  clearTimeout(timer)
  timer = null
  if (!QUEUE.length) return
  const batch = QUEUE.splice(0, 200)
  try {
    fetch('/api/diagnostics/client', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ events: batch }), keepalive: true, __nolog: true }).catch(() => {})
  } catch { /* sin red */ }
}
const send = (event, detail = '', data = {}, level = 'info') => {
  if (!globalThis.window?.__clientlog) return
  QUEUE.push({ event, detail: String(detail ?? '').slice(0, 8000), data, level, t: Date.now() })
  if (QUEUE.length >= 40) flush()
  else if (!timer) timer = setTimeout(flush, 800)
}
export const clientLog = send
const clip = (s, n = 200) => String(s ?? '').replace(/\s+/g, ' ').slice(0, n)

// Lo guardado en el navegador (chats, borradores, historial del cuadro, proyectos) es contenido del usuario: solo se anota el valor de los
// ajustes sencillos («dark», «1.05», «es»); de lo demás, la longitud. Antes viajaban los primeros 120 caracteres, títulos de chat incluidos.
const CONTENT_KEY = /conversation|prompt|draft|histor|project|queue|note|instruc|folder|memor|style_?custom|profile|name/i
export const storedValue = (k, v) => (v == null ? '' : /^[\w.:#%+-]{0,32}$/.test(String(v)) && !CONTENT_KEY.test(k) ? String(v) : `[${String(v).length} caracteres]`)

// Filas del historial, mensajes, proyectos y diálogos con texto del usuario: se anota qué se pulsó, no lo que pone.
const USER_TEXT = '.sb-row,.sb-chat,.sb-history,[class*=msg],[class*=bubble],[class*=thread],[class*=conv],[class*=proj],[class*=mem-],[class*=file],[contenteditable]'

function describe(el) {
  if (!el || !el.tagName) return ''
  const t = el.closest?.('button,a,[role=button],[role=tab],[role=menuitem],summary,label,select,input,textarea,[data-testid],[data-action]') || el
  const tag = t.tagName.toLowerCase()
  const parts = [tag]
  if (t.id) parts.push('#' + t.id)
  const cls = (typeof t.className === 'string' ? t.className : '').split(/\s+/).filter(Boolean).slice(0, 3).join('.')
  if (cls) parts.push('.' + cls)
  const privado = !!t.closest?.(USER_TEXT)
  const name = (privado ? null : t.getAttribute?.('aria-label') || t.getAttribute?.('title')) || t.getAttribute?.('data-testid') || t.getAttribute?.('data-action')
  const txt = privado || tag === 'input' || tag === 'textarea' ? '' : clip(t.innerText || t.textContent, 40)
  return parts.join('') + (name ? ` [${clip(name, 60)}]` : '') + (txt ? ` «${txt}»` : '')
}

function patchFetch(cleanup) {
  const orig = window.fetch
  if (!orig || orig.__logged) return
  const wrapped = async function (input, init) {
    const url = typeof input === 'string' ? input : input?.url || ''
    const path = url.replace(/^https?:\/\/[^/]+/, '')
    if (init?.__nolog || SKIP_URL.test(path)) return orig.apply(this, arguments)
    const method = (init?.method || input?.method || 'GET').toUpperCase()
    if (POLL.test(path) && method === 'GET') {            // sondeos: como mucho uno cada 5 s por ruta, salvo fallos
      const k = path.split('?')[0].replace(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g, ':id'), now = Date.now()
      if (now - (lastPoll.get(k) || 0) < 5000) {
        try { return await orig.apply(this, arguments) } catch (e) { send(`red · ${method} ${k} FALLÓ`, `${e?.name}: ${e?.message}`, {}, 'error'); throw e }
      }
      lastPoll.set(k, now)
    }
    const t0 = performance.now()
    try {
      const r = await orig.apply(this, arguments)
      const ms = Math.round(performance.now() - t0)
      send(`red · ${method} ${path.split('?')[0]} → ${r.status}`, '', { ms,
        tipo: r.headers?.get?.('content-type') || undefined }, r.status >= 500 ? 'error' : r.status >= 400 || ms > 4000 ? 'warn' : 'info')
      return r
    } catch (e) {
      send(`red · ${method} ${path.split('?')[0]} FALLÓ (sin respuesta)`, `${e?.name}: ${e?.message}`, { ms: Math.round(performance.now() - t0), online: navigator.onLine }, 'error')
      throw e
    }
  }
  wrapped.__logged = true
  window.fetch = wrapped
  cleanup(() => { if (window.fetch === wrapped) window.fetch = orig })
}

function patchStorage(cleanup) {
  try {
    const sp = Storage.prototype, set = sp.setItem, del = sp.removeItem
    if (set.__logged) return
    sp.setItem = function (k, v) {
      let prev
      try { prev = this.getItem(k) } catch { /* privado */ }
      set.apply(this, arguments)
      if (SECRET.test(k) || prev === String(v)) return
      send(`ajuste · ${this === window.localStorage ? 'local' : 'sesión'} · ${k}`, '', {
        de: SECRET.test(String(prev)) ? '…' : storedValue(k, prev),
        a: SECRET.test(String(v)) ? '…' : storedValue(k, v),
      })
    }
    sp.setItem.__logged = true
    sp.removeItem = function (k) { del.apply(this, arguments); if (!SECRET.test(k)) send(`ajuste · borrado · ${k}`) }
    const wrappedSet = sp.setItem, wrappedDelete = sp.removeItem
    cleanup(() => {
      if (sp.setItem === wrappedSet) sp.setItem = set
      if (sp.removeItem === wrappedDelete) sp.removeItem = del
    })
  } catch { /* sin storage */ }
}

function patchConsole(cleanup) {
  for (const lvl of ['error', 'warn']) {
    const o = console[lvl]
    const wrapped = function (...a) {
      try { send(`consola.${lvl}`, a.map(x => (x instanceof Error ? x.stack || x.message : typeof x === 'object' ? JSON.stringify(x) : String(x))).join(' ').slice(0, 4000), {}, lvl === 'error' ? 'error' : 'warn') } catch { /* nada */ }
      return o.apply(this, a)
    }
    console[lvl] = wrapped
    cleanup(() => { if (console[lvl] === wrapped) console[lvl] = o })
  }
}

function watchDom(cleanup) {
  const root = document.documentElement
  const mo = new MutationObserver((ms) => {
    for (const m of ms) {
      if (m.type !== 'attributes') continue
      const n = m.attributeName
      if (n === 'style') continue
      const now = root.getAttribute(n)
      send(`pantalla · <html ${n}>`, '', { de: clip(m.oldValue, 160), a: clip(now, 160) })
    }
  })
  mo.observe(root, { attributes: true, attributeOldValue: true, attributeFilter: ['data-theme', 'class', 'lang', 'data-design', 'data-bg', 'data-density', 'data-fps', 'data-contrast', 'data-motion'] })
  cleanup(() => mo.disconnect())
  const body = document.body
  if (!body) return
  const bodyObserver = new MutationObserver((ms) => {
    for (const m of ms) if (m.attributeName !== 'style') send(`pantalla · <body ${m.attributeName}>`, '', { de: clip(m.oldValue, 160), a: clip(body.getAttribute(m.attributeName), 160) })
  })
  bodyObserver.observe(body, { attributes: true, attributeOldValue: true, attributeFilter: ['class', 'data-theme', 'data-view', 'data-tab'] })
  cleanup(() => bodyObserver.disconnect())
}

export function stopClientLog() {
  generation += 1
  teardown?.()
  teardown = null
}

export async function initClientLog() {
  const started = generation
  try {
    const res = await fetch('/api/diagnostics')
    if (!res.ok || (await res.json()).available !== true) return
  } catch { return }
  if (started !== generation || window.__clientlog) return
  window.__clientlog = true
  const controller = new AbortController()
  const { signal } = controller
  const callbacks = []
  const cleanup = fn => callbacks.push(fn)
  const listen = (target, type, fn, capture = false) => target.addEventListener(type, fn, { capture, signal })
  teardown = () => {
    flush()
    window.__clientlog = false
    controller.abort()
    for (const fn of callbacks.reverse()) fn()
    lastPoll.clear()
  }
  patchFetch(cleanup); patchStorage(cleanup); patchConsole(cleanup)
  const nav = performance.getEntriesByType?.('navigation')?.[0]
  send('pantalla · arranque', navigator.userAgent, { url: location.href, idioma: navigator.language, ventana: `${innerWidth}x${innerHeight}`, dpr: devicePixelRatio,
    online: navigator.onLine, carga_ms: nav ? Math.round(nav.loadEventEnd || nav.domContentLoadedEventEnd) : undefined,
    tema_sistema: matchMedia?.('(prefers-color-scheme: dark)').matches ? 'oscuro' : 'claro', mov_reducido: matchMedia?.('(prefers-reduced-motion: reduce)').matches })
  listen(window, 'error', (e) => {
    if (e.target && e.target !== window && (e.target.src || e.target.href)) send('recurso no cargó', e.target.src || e.target.href, { etiqueta: e.target.tagName }, 'error')
    else send('error de JavaScript', `${e.message}\n${e.filename}:${e.lineno}:${e.colno}\n${e.error?.stack || ''}`, {}, 'error')
  }, true)
  listen(window, 'unhandledrejection', (e) => send('promesa rechazada', String(e.reason?.stack || e.reason || ''), {}, 'error'))
  listen(document, 'click', (e) => send('clic', describe(e.target), { x: e.clientX, y: e.clientY }), true)
  listen(document, 'change', (e) => {
    const el = e.target, tag = el?.tagName?.toLowerCase()
    if (!el || !['input', 'select', 'textarea'].includes(tag)) return
    const tipo = el.type || tag, texto = tag === 'textarea' || ['text', 'search', 'email', 'url', 'tel', 'number', 'password'].includes(tipo)
    send(`cambio · ${describe(el)}`, '', texto ? { tipo, longitud: String(el.value || '').length } : { tipo, valor: tipo === 'checkbox' || tipo === 'radio' ? !!el.checked : clip(el.value, 80) })
  }, true)
  listen(document, 'submit', (e) => send('formulario enviado', describe(e.target)), true)
  listen(document, 'keydown', (e) => {
    if (e.key === 'Escape' || e.metaKey || e.ctrlKey || e.key === 'F5') send(`tecla · ${e.metaKey ? '⌘' : ''}${e.ctrlKey ? 'Ctrl+' : ''}${e.shiftKey ? 'Mayús+' : ''}${e.key}`, describe(e.target))
  }, true)
  listen(document, 'drop', (e) => send('archivos soltados', '', { n: e.dataTransfer?.files?.length || 0, tamaños: [...(e.dataTransfer?.files || [])].map(f => f.size).slice(0, 10) }), true)
  listen(document, 'paste', (e) => send('pegado', describe(e.target), { longitud: (e.clipboardData?.getData('text') || '').length, archivos: e.clipboardData?.files?.length || 0 }), true)
  for (const ev of ['online', 'offline', 'popstate', 'hashchange', 'pagehide', 'pageshow', 'beforeunload'])
    listen(window, ev, () => { send(`ventana · ${ev}`, location.href, { online: navigator.onLine }); if (ev === 'pagehide' || ev === 'beforeunload') flush() })
  listen(document, 'visibilitychange', () => send(`ventana · ${document.visibilityState === 'hidden' ? 'oculta' : 'visible'}`))
  let rz; listen(window, 'resize', () => { clearTimeout(rz); rz = setTimeout(() => send('ventana · tamaño', '', { ventana: `${innerWidth}x${innerHeight}` }), 400) })
  cleanup(() => clearTimeout(rz))
  const observe = (type, handle) => {
    try {
      const observer = new PerformanceObserver(handle)
      observer.observe({ entryTypes: [type] })
      cleanup(() => observer.disconnect())
    } catch { /* navegador sin soporte */ }
  }
  observe('longtask', l => { for (const e of l.getEntries()) if (e.duration > 200) send('rendimiento · tarea larga', '', { ms: Math.round(e.duration) }, e.duration > 1000 ? 'warn' : 'info') })
  observe('paint', l => { for (const e of l.getEntries()) send('rendimiento · pintado', e.name, { ms: Math.round(e.startTime) }) })
  if (document.body) watchDom(cleanup)
  else listen(document, 'DOMContentLoaded', () => watchDom(cleanup))
  const memoryPoll = setInterval(() => { if (document.hidden) return; const m = performance.memory; if (m) send('rendimiento · memoria JS', '', { usada_mb: Math.round(m.usedJSHeapSize / 1048576), total_mb: Math.round(m.totalJSHeapSize / 1048576) }) }, 60000)
  cleanup(() => clearInterval(memoryPoll))
}

if (import.meta.hot) import.meta.hot.dispose(stopClientLog)
