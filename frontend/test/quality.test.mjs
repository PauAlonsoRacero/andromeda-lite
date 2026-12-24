import test from 'node:test'
import assert from 'node:assert/strict'
import { ciBar, qualityState, missing, formatCi } from '../src/widgets/quality.js'

test('barra de intervalo acotada a 0..100 y con ancho mínimo visible', () => {
  assert.deepEqual(ciBar(50, [40.4, 59.6]), { left: 40.4, width: 59.6 - 40.4, point: 50 })
  assert.equal(ciBar(100, [34, 100]).width, 66)
  assert.ok(ciBar(50, [50, 50]).width >= 1)
  assert.equal(ciBar(null, null), null)
  assert.equal(ciBar(120, [-5, 130]).left, 0)
})
test('sin votos suficientes no hay estado (no se pinta de verde)', () => {
  assert.equal(qualityState({ enough: false, ci: [90, 100] }), 'none')
  assert.equal(qualityState(null), 'none')
})
test('con votos suficientes juzga por el límite inferior', () => {
  assert.equal(qualityState({ enough: true, ci: [82, 96] }), 'ok')
  assert.equal(qualityState({ enough: true, ci: [65, 90] }), 'warn')
  assert.equal(qualityState({ enough: true, ci: [40, 80] }), 'bad')
})
test('votos que faltan y formato con intervalo', () => {
  assert.equal(missing({ n: 12 }, 30), 18); assert.equal(missing({ n: 40 }, 30), 0)
  assert.equal(formatCi({ rate: 80, ci: [60.2, 91.1] }), '80 % (60.2–91.1 %)'); assert.equal(formatCi({ rate: null }), '—')
})
