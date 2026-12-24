import test from 'node:test'
import assert from 'node:assert/strict'
import { shouldAttachPaste, clampPaste, enqueue, dequeue, LONG_PASTE, MAX_QUEUE } from '../src/services/composer.js'

test('solo lo que supera el límite pasa a adjunto', () => {
  assert.equal(shouldAttachPaste('x'.repeat(LONG_PASTE)), false)
  assert.equal(shouldAttachPaste('x'.repeat(LONG_PASTE + 1)), true)
  assert.equal(shouldAttachPaste(undefined), false)
})
test('clampPaste respeta el tope por archivo y el espacio total', () => {
  assert.deepEqual(clampPaste('abcdef', 4, 100), { text: 'abcd', cut: true })
  assert.deepEqual(clampPaste('abcdef', 100, 3), { text: 'abc', cut: true })
  assert.deepEqual(clampPaste('abc', 10, 10), { text: 'abc', cut: false })
  assert.deepEqual(clampPaste('abc', 10, 0), { text: '', cut: true })
})
test('la cola ignora vacíos y repetidos seguidos, y tiene tope', () => {
  let q = []
  assert.equal(enqueue(q, '  ').added, false)
  q = enqueue(q, ' hola ').queue
  assert.deepEqual(q, ['hola'])
  assert.equal(enqueue(q, 'hola').added, false)
  for (let i = 0; i < 10; i++) q = enqueue(q, 'm' + i).queue
  assert.equal(q.length, MAX_QUEUE)
})
test('dequeue respeta el orden', () => {
  assert.deepEqual(dequeue(['a', 'b']), { next: 'a', queue: ['b'] })
  assert.deepEqual(dequeue([]), { next: null, queue: [] })
})
