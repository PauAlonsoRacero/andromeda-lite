import test from 'node:test'
import assert from 'node:assert/strict'
import { nextTab } from '../src/services/tabs.js'

const ids = ['ab', 'registry']
test('flechas: circular en ambos sentidos', () => {
  assert.equal(nextTab(ids, 'ab', 'ArrowRight'), 'registry')
  assert.equal(nextTab(ids, 'registry', 'ArrowRight'), 'ab')
  assert.equal(nextTab(ids, 'ab', 'ArrowLeft'), 'registry')
})
test('Home y End', () => {
  assert.equal(nextTab(['a', 'b', 'c'], 'b', 'Home'), 'a')
  assert.equal(nextTab(['a', 'b', 'c'], 'b', 'End'), 'c')
})
test('RTL invierte las flechas', () => {
  assert.equal(nextTab(['a', 'b', 'c'], 'b', 'ArrowLeft', true), 'c')
})
test('otras teclas y entradas raras no hacen nada', () => {
  assert.equal(nextTab(ids, 'ab', 'x'), null)
  assert.equal(nextTab([], 'ab', 'ArrowRight'), null)
  assert.equal(nextTab(ids, 'desconocido', 'ArrowRight'), 'registry')
})
