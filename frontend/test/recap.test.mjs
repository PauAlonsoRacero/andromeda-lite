import test from 'node:test'
import assert from 'node:assert/strict'
import { scaleBars, peakHour, hh, isEmptyRecap } from '../src/widgets/recap.js'

test('scaleBars: máximo al 100 %, ceros sin barra, mínimo visible', () => {
  assert.deepEqual(scaleBars([0, 5, 10]), [0, 50, 100])
  assert.deepEqual(scaleBars([0, 0]), [0, 0])
  assert.equal(scaleBars([1, 1000])[0], 4)
  assert.deepEqual(scaleBars(null), [])
  assert.deepEqual(scaleBars([NaN, -3, 2]), [0, 0, 100])
})
test('peakHour y hh', () => {
  assert.equal(peakHour([0, 0, 3, 7, 7]), 3)
  assert.equal(peakHour(new Array(24).fill(0)), null)
  assert.equal(peakHour(undefined), null)
  assert.equal(hh(7), '07:00')
})
test('isEmptyRecap', () => {
  assert.equal(isEmptyRecap(null), true)
  assert.equal(isEmptyRecap({ messages: { user: 0, assistant: 0 } }), true)
  assert.equal(isEmptyRecap({ messages: { user: 1, assistant: 0 } }), false)
})
