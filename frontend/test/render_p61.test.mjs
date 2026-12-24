import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createSmoother, smoothStep } from '../src/services/sse.js'
import { makeIncremental } from '../src/services/incremental.js'

function fakeRaf() {
  const q = []; let t = 0
  return { raf: (f) => { q.push(f); return q.length }, caf: () => { q.length = 0 }, step(ms = 16.7) { t += ms; const f = q.shift(); f && f(t) }, n: () => q.length }
}
const opts = (r, o = {}) => ({ raf: r.raf, caf: r.caf, reducedMotion: () => false, hidden: () => false, ...o })

test('buffer recibido separado del visible y tope por fotograma', () => {
  const r = fakeRaf(); let vis = ''
  const s = createSmoother((x) => { vis += x }, opts(r, { maxPerFrame: 50 }))
  s.push('x'.repeat(1000))
  assert.equal(vis, '')
  r.step()
  assert.ok(vis.length > 0 && vis.length <= 50)
  assert.equal(s.pending(), 1000 - vis.length)
})

test('final rápido: lo que ya llegó se vuelca entero al terminar', async () => {
  const r = fakeRaf(); let vis = ''
  const s = createSmoother((x) => { vis += x }, opts(r))
  s.push('a'.repeat(5000))
  await s.flush()
  assert.equal(vis.length, 5000)
})

test('movimiento reducido y segundo plano: sin animación', () => {
  const r = fakeRaf(); let vis = ''
  createSmoother((x) => { vis += x }, opts(r, { reducedMotion: () => true })).push('hola')
  assert.equal(vis, 'hola')
  let v2 = ''
  createSmoother((x) => { v2 += x }, opts(r, { hidden: () => true })).push('adiós')
  assert.equal(v2, 'adiós')
})

test('cancelar descarta lo pendiente', () => {
  const r = fakeRaf(); let vis = ''
  const s = createSmoother((x) => { vis += x }, opts(r))
  s.push('texto largo')
  s.cancel()
  r.step()
  assert.equal(vis, '')
})

test('no parte emojis entre fotogramas', () => {
  const r = fakeRaf(); const trozos = []
  const s = createSmoother((x) => trozos.push(x), opts(r, { maxPerFrame: 1 }))
  s.push('🦤🦤')
  for (let i = 0; i < 6; i++) r.step()
  assert.deepEqual(trozos, ['🦤', '🦤'])
})

test('fences incompletos, enlaces e imágenes maliciosos en la cola: escapados', () => {
  const inc = makeIncremental((x) => `<md>${x.length}</md>`)
  const r = inc('Hola\n\n```js\nalert(1)\n<img src=x onerror=alert(1)> [x](javascript:alert(1))')
  assert.ok(!r.tailHtml.includes('<img') && r.tailHtml.includes('&lt;img'))
})

test('con selección activa no se sustituye el HTML ya pintado', () => {
  let sel = false, n = 0
  const inc = makeIncremental((x) => { n++; return `<p>${x}</p>` }, { hold: () => sel })
  inc('uno\n\n')
  sel = true
  const r = inc('uno\n\ndos\n\ntres')
  assert.equal(n, 1); assert.ok(r.held && r.tail.startsWith('dos'))
  sel = false
  inc('uno\n\ndos\n\ntres')
  assert.equal(n, 2)
})

test('salida extensa: coste del recorte por fotograma acotado (medido en este entorno, no FPS)', () => {
  const r = fakeRaf(); let vis = 0
  const s = createSmoother((x) => { vis += x.length }, opts(r, { maxPerFrame: 4000 }))
  s.push('z'.repeat(2_000_000))
  const t0 = performance.now()
  for (let i = 0; i < 200 && s.pending(); i++) r.step()
  const ms = (performance.now() - t0) / 200
  assert.ok(vis <= 200 * 4000)
  assert.ok(ms < 5, `${ms.toFixed(3)} ms/fotograma`)
  assert.equal(smoothStep(1000, 16, 3), 3)
})
