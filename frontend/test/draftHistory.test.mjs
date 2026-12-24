import test from 'node:test'
import assert from 'node:assert/strict'
import { addDraft } from '../src/services/draftHistory.js'

test('el editor conserva ocho pares de borradores y permite recuperar texto vacío', () => {
  let h = []
  for (let i = 0; i < 10; i++) h = addDraft(h, String(i), 'a', '')
  assert.equal(h.length, 8)
  assert.equal(h[0].after, '')
  assert.equal(h[7].instruction, '2')
  assert.equal(addDraft(h, 'nada', 'a', 'a'), h)
  assert.equal(addDraft(h, 'error', 'a', null), h)
})
