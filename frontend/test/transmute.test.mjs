import test from 'node:test'
import assert from 'node:assert/strict'
import { coverRadius, canTransmute } from '../src/services/transmute.js'

test('el radio cubre la esquina más lejana', () => {
  assert.equal(Math.round(coverRadius(0, 0, 300, 400)), 500)
  assert.equal(Math.round(coverRadius(1, 1, 300, 400)), 500)
  assert.equal(Math.round(coverRadius(0.5, 0.5, 300, 400)), 250)
})
test('sin API o con reducir movimiento no transmuta', () => {
  assert.equal(canTransmute({}, {}), false)
  const doc = { documentElement: {} }
  assert.equal(canTransmute(doc, { matchMedia: () => ({ matches: true }) }), false)
  assert.equal(canTransmute(doc, { matchMedia: () => ({ matches: false }) }), true)
})

import { changedKey } from '../src/services/transmute.js'
test('la primera pintura no se anima; un cambio real sí; sin cambio no', () => {
  assert.equal(changedKey(null, 'a'), false)
  assert.equal(changedKey('a', 'a'), false)
  assert.equal(changedKey('a', 'b'), true)
})
