import { test } from 'node:test'
import assert from 'node:assert/strict'
import { measured, consoleIndex } from '../src/services/tasks.js'

test('NEW-47: desconocido nunca se inventa', () => {
  assert.equal(measured({ value: null, source: 'unknown' }), null)
  assert.equal(measured({ value: 5, source: 'estimated' }), null)
  assert.equal(measured(undefined), null)
})

test('NEW-47: formatos medidos', () => {
  assert.equal(measured({ value: 12.4, source: 'measured' }, 's'), '12 s')
  assert.equal(measured({ value: 125, source: 'measured' }, 's'), '2 min 5 s')
  assert.equal(measured({ value: 1500, source: 'measured' }), '1.5k')
  assert.equal(measured({ value: 0.5, currency: 'EUR', source: 'measured' }, 'cost'), '0.50 EUR')
})

test('NEW-47: índice de la consola', () => {
  assert.deepEqual(Object.keys(consoleIndex({ items: [{ id: 'a' }, { id: 'b' }] })), ['a', 'b'])
  assert.deepEqual(consoleIndex(null), {})
})
