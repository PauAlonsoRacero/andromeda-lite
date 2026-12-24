import test from 'node:test'
import assert from 'node:assert/strict'
import { effectiveThresholds, parseThresholds, shouldNotify, COOLDOWN_MS } from '../src/widgets/alerts.js'

const w = { id: 'latency_p95', thresholds: { warn: 20000, bad: 60000, dir: 'up' } }
const wd = { id: 'tok_per_s', thresholds: { warn: 8, bad: 3, dir: 'down' } }

test('override válido sustituye; inválido se ignora; sin umbrales no inventa', () => {
  assert.deepEqual(effectiveThresholds(w, { latency_p95: { warn: 1000, bad: 5000 } }), { warn: 1000, bad: 5000, dir: 'up' })
  assert.deepEqual(effectiveThresholds(w, { latency_p95: { warn: 9000, bad: 5000 } }), w.thresholds)   // orden roto
  assert.deepEqual(effectiveThresholds(w, { latency_p95: { warn: 'x', bad: 5 } }), w.thresholds)
  assert.deepEqual(effectiveThresholds(wd, { tok_per_s: { warn: 10, bad: 5 } }), { warn: 10, bad: 5, dir: 'down' })
  assert.equal(effectiveThresholds({ id: 'requests' }, { requests: { warn: 1, bad: 2 } }), undefined)
})
test('parseThresholds valida número y orden según dirección', () => {
  assert.deepEqual(parseThresholds('10', '20'), { th: { warn: 10, bad: 20 } })
  assert.deepEqual(parseThresholds('2,5', '3', 'up'), { th: { warn: 2.5, bad: 3 } })
  assert.equal(parseThresholds('', '3').error, 'number')
  assert.equal(parseThresholds('a', '3').error, 'number')
  assert.equal(parseThresholds('20', '10', 'up').error, 'order')
  assert.equal(parseThresholds('3', '8', 'down').error, 'order')
  assert.deepEqual(parseThresholds('8', '3', 'down'), { th: { warn: 8, bad: 3 } })
})
test('avisa solo al entrar en bad y respeta el enfriamiento', () => {
  const t0 = 1_000_000
  assert.equal(shouldNotify('ok', 'bad', 0, t0), true)
  assert.equal(shouldNotify('warn', 'bad', 0, t0), true)
  assert.equal(shouldNotify('bad', 'bad', 0, t0), false)
  assert.equal(shouldNotify('ok', 'warn', 0, t0), false)
  assert.equal(shouldNotify('ok', 'bad', t0 - 1000, t0), false)
  assert.equal(shouldNotify('ok', 'bad', t0 - COOLDOWN_MS, t0), true)
})
import { visibleWidgets, toggleHidden } from '../src/widgets/alerts.js'
test('diseño guardado: oculta por vista sin mutar y limpia al volver a mostrar', () => {
  const list = [{ id: 'a' }, { id: 'b' }, { id: 'c' }]
  assert.deepEqual(visibleWidgets(list, { salud: ['b'] }, 'salud').map(w => w.id), ['a', 'c'])
  assert.deepEqual(visibleWidgets(list, { salud: ['b'] }, 'agente').map(w => w.id), ['a', 'b', 'c'])
  assert.equal(visibleWidgets(list, 'roto', 'salud').length, 3)
  const h0 = {}
  const h1 = toggleHidden(h0, 'salud', 'b')
  assert.deepEqual(h1, { salud: ['b'] }); assert.deepEqual(h0, {})
  assert.deepEqual(toggleHidden(h1, 'salud', 'b'), {})
})
