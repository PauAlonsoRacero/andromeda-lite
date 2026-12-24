import test from 'node:test'
import assert from 'node:assert/strict'
import { makeCoalescer } from '../src/services/coalesce.js'

function fakeTimers() {
  let id = 0; const q = new Map()
  return { setT: (f) => { q.set(++id, f); return id }, clearT: (i) => q.delete(i), fire() { const fs = [...q.values()]; q.clear(); fs.forEach((f) => f()) }, n: () => q.size }
}

test('una ráfaga de guardados se convierte en uno, con el último valor', () => {
  const t = fakeTimers(), got = []
  const c = makeCoalescer((v) => got.push(v), 250, t)
  c.push('a'); c.push('b'); c.push('c')
  assert.equal(t.n(), 1); assert.deepEqual(got, [])
  t.fire()
  assert.deepEqual(got, ['c'])
})

test('flush guarda lo pendiente al momento y cancela la espera; sin pendiente no hace nada', () => {
  const t = fakeTimers(), got = []
  const c = makeCoalescer((v) => got.push(v), 250, t)
  c.flush(); assert.deepEqual(got, [])
  c.push(1); c.flush()
  assert.deepEqual(got, [1]); assert.equal(t.n(), 0); assert.equal(c.pending(), false)
  t.fire(); assert.deepEqual(got, [1])
})

test('tras guardar, el siguiente cambio vuelve a programarse', () => {
  const t = fakeTimers(), got = []
  const c = makeCoalescer((v) => got.push(v), 250, t)
  c.push('x'); t.fire(); c.push('y'); t.fire()
  assert.deepEqual(got, ['x', 'y'])
})

test('un valor falsy (lista vacía, 0) también se guarda', () => {
  const t = fakeTimers(), got = []
  const c = makeCoalescer((v) => got.push(v), 250, t)
  c.push([]); c.push(0); t.fire()
  assert.deepEqual(got, [0])
})
