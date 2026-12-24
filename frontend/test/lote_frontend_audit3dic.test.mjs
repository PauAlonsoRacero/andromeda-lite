import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import vm from 'node:vm'
import { pollWithRetry, esTransitorio } from '../src/services/sse.js'
import { interceptorBearer } from '../src/stores/auth.js'

// ---- index.html: capturador global ----
function cargarCapturador() {
  const html = fs.readFileSync(new URL('../index.html', import.meta.url), 'utf8')
  const code = html.match(/<script>([\s\S]*?)<\/script>/)[1]
  const listeners = {}
  const els = []
  const mk = (tag) => ({ tag, children: [], style: {}, listeners: {}, setAttribute() {}, appendChild(c) { this.children.push(c); c.parentNode = this }, removeChild(c) { this.children = this.children.filter(x => x !== c); c.parentNode = null }, addEventListener(n, f) { this.listeners[n] = f }, textContent: '' })
  const body = mk('body')
  const document = { body, createElement: mk, getElementById: (id) => body.children.find(c => c.id === id) || null }
  let reloads = 0
  const window = { addEventListener: (n, f) => { listeners[n] = f } }
  vm.runInNewContext(code, { window, document, location: { reload: () => { reloads++ } }, TypeError })
  return { window, body, listeners, reloads: () => reloads }
}
const overlay = (c) => c.body.children.find(x => x.id === 'fatal-err')

test('overlay: errores benignos no lo muestran', () => {
  const c = cargarCapturador()
  for (const m of ['ResizeObserver loop completed with undelivered notifications.', 'Failed to fetch', 'Load failed', 'NetworkError when attempting to fetch resource.']) {
    c.listeners.error({ message: m })
    c.listeners.unhandledrejection({ reason: new Error(m) })
  }
  c.listeners.unhandledrejection({ reason: { name: 'AbortError', message: 'x' } })
  c.listeners.unhandledrejection({ reason: { isAxiosError: true, message: 'x' } })
  assert.equal(overlay(c), undefined)
})

test('overlay: fallo real de arranque lo muestra, es descartable y recargable', () => {
  const c = cargarCapturador()
  c.listeners.error({ message: 'boom', filename: 'a.js', lineno: 3 })
  const o = overlay(c)
  assert.ok(o)
  const bar = o.children.find(x => x.tag === 'div')
  const [rel, cerrar] = bar.children
  assert.ok(rel.listeners.click && cerrar.listeners.click)
  rel.listeners.click(); assert.equal(c.reloads(), 1)
  cerrar.listeners.click(); assert.equal(overlay(c), undefined)
})

test('overlay: tras montar la app ya no se muestra, ni con __andromedaFatal', () => {
  const c = cargarCapturador()
  c.window.__andromedaMounted = true
  c.listeners.error({ message: 'boom' })
  c.listeners.unhandledrejection({ reason: new Error('boom') })
  c.window.__andromedaFatal(new Error('x'))
  assert.equal(overlay(c), undefined)
})

test('overlay: __andromedaFatal antes de montar lo muestra', () => {
  const c = cargarCapturador()
  c.window.__andromedaFatal(new Error('chunk'))
  assert.ok(overlay(c))
})

test('index.jsx monta dentro de ErrorBoundary y marca montado', () => {
  const s = fs.readFileSync(new URL('../src/index.jsx', import.meta.url), 'utf8')
  assert.match(s, /<ErrorBoundary[^>]*><View \/><\/ErrorBoundary>/)
  assert.match(s, /__andromedaMounted = true/)
})

// ---- auth: Bearer solo a origen local ----
test('interceptorBearer: solo origen local y sin defaults globales', () => {
  const add = interceptorBearer(() => 'tok', 'http://127.0.0.1:8771')
  assert.equal(add({ url: '/api/x', headers: {} }).headers.Authorization, 'Bearer tok')
  assert.equal(add({ url: 'http://127.0.0.1:8771/api/x', headers: {} }).headers.Authorization, 'Bearer tok')
  assert.equal(add({ url: 'https://externo.com/a', headers: {} }).headers.Authorization, undefined)
  assert.equal(add({ url: '//externo.com/a', headers: {} }).headers.Authorization, undefined)
  assert.equal(add({ url: '/a', baseURL: 'https://externo.com', headers: {} }).headers.Authorization, undefined)
  assert.equal(add({ url: '/a', headers: { Authorization: 'Bearer otro' } }).headers.Authorization, 'Bearer otro')
  assert.equal(interceptorBearer(() => null, 'http://127.0.0.1:8771')({ url: '/a', headers: {} }).headers.Authorization, undefined)
})

test('auth.js ya no escribe cabeceras en axios.defaults', () => {
  const s = fs.readFileSync(new URL('../src/stores/auth.js', import.meta.url), 'utf8')
  assert.doesNotMatch(s, /defaults\.headers\.common\[[^\]]+\]\s*=/)
})

// ---- sse: sondeo con reintento ----
const resp = (status, body = {}) => ({ ok: status >= 200 && status < 300, status, json: async () => body })

test('pollWithRetry: reintenta fallos transitorios y devuelve el JSON', async () => {
  const seq = [() => { throw new TypeError('Load failed') }, () => resp(503), () => resp(200, { done: true })]
  let n = 0; const waits = []
  const d = await pollWithRetry(() => seq[n++](), { sleep: async (ms) => { waits.push(ms) } })
  assert.deepEqual(d, { done: true }); assert.equal(n, 3); assert.deepEqual(waits, [300, 900])
})

test('pollWithRetry: agota 3 intentos y lanza', async () => {
  let n = 0
  await assert.rejects(pollWithRetry(async () => { n++; return resp(500) }, { sleep: async () => {} }), /HTTP 500/)
  assert.equal(n, 3)
})

test('pollWithRetry: 404 y Abort no se reintentan; cancelado devuelve null', async () => {
  let n = 0
  await assert.rejects(pollWithRetry(async () => { n++; return resp(404) }, { sleep: async () => {} }), (e) => e.status === 404)
  assert.equal(n, 1)
  n = 0
  await assert.rejects(pollWithRetry(async () => { n++; const e = new Error('a'); e.name = 'AbortError'; throw e }, { sleep: async () => {} }), (e) => e.name === 'AbortError')
  assert.equal(n, 1)
  assert.equal(await pollWithRetry(async () => resp(200), { isStopped: () => true }), null)
  assert.ok(esTransitorio(429) && esTransitorio(502) && !esTransitorio(403))
})
