import test from 'node:test'
import assert from 'node:assert/strict'
import { nextIndex, FOCUSABLE } from '../src/services/focustrap.js'

test('Tab da la vuelta dentro del diálogo', () => {
  assert.equal(nextIndex(3, 2, false), 0)
  assert.equal(nextIndex(3, 0, true), 2)
  assert.equal(nextIndex(3, 1, false), 2)
})
test('foco fuera del diálogo: entra por el primero (o el último con Mayús)', () => {
  assert.equal(nextIndex(4, -1, false), 0)
  assert.equal(nextIndex(4, -1, true), 3)
  assert.equal(nextIndex(0, -1, false), -1)
})
test('los controles deshabilitados y tabindex=-1 no cuentan', () => {
  assert.ok(FOCUSABLE.includes('button:not([disabled])') && FOCUSABLE.includes(':not([tabindex="-1"])'))
})
