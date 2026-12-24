import test from 'node:test'
import assert from 'node:assert/strict'
import { relativePoint, hexToP3, supportsWideGamut } from '../src/services/glass.js'

test('relativePoint normaliza y acota a 0–100', () => {
  const r = { left: 100, top: 50, width: 200, height: 100 }
  assert.deepEqual(relativePoint(200, 100, r), { x: 50, y: 50 })
  assert.deepEqual(relativePoint(0, 0, r), { x: 0, y: 0 })
  assert.deepEqual(relativePoint(900, 900, r), { x: 100, y: 100 })
  assert.deepEqual(relativePoint(5, 5, { left: 0, top: 0, width: 0, height: 0 }), { x: 50, y: 50 })
})
test('hexToP3 convierte hex válido y rechaza el resto', () => {
  assert.equal(hexToP3('#0a84ff'), 'color(display-p3 0.0392 0.5176 1.0000)')
  assert.equal(hexToP3('azul'), null)
  assert.equal(hexToP3('#fff'), null)
  assert.equal(hexToP3(undefined), null)
})
test('sin navegador no hay gama ancha (y no lanza)', () => {
  assert.equal(supportsWideGamut(), false)
})
