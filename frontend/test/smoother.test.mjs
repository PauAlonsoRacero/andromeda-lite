import test from 'node:test'
import assert from 'node:assert/strict'
import { smoothStep } from '../src/services/sse.js'

function drain(len, hz) {
  const dt = 1000 / hz
  let t = 0, q = len
  while (q > 0 && t < 5000) { q -= smoothStep(q, dt); t += dt }
  return t
}

test('el reparto depende del tiempo: 60 y 144 Hz tardan casi lo mismo', () => {
  for (const len of [30, 300, 3000]) {
    const a = drain(len, 60), b = drain(len, 144)
    assert.ok(Math.abs(a - b) < 80, `${len}: ${a} vs ${b}`)
  }
})
test('a 60 Hz se comporta como el reparto anterior (len/18 por fotograma, mínimo 2)', () => {
  const viejo = (len) => { let t = 0, q = len; while (q > 0) { q -= Math.min(q, Math.max(2, Math.ceil(q / 18))); t += 1000 / 60 } return t }
  for (const len of [40, 400, 4000]) assert.ok(Math.abs(drain(len, 60) - viejo(len)) <= viejo(len) * 0.25 + 40, `${len}: ${drain(len, 60)} vs ${viejo(len)}`)
})
test('siempre avanza al menos 1 carácter y nunca más de los pendientes', () => {
  assert.equal(smoothStep(0, 16), 0)
  assert.equal(smoothStep(1, 1), 1)
  assert.ok(smoothStep(500, 7) <= 500)
  assert.equal(smoothStep(3, 16), 3 >= 2 ? 2 : 3)
})
