// BANCO-RAPIDO-CLASES: agrupación por clase (adaptado → compatible → solo chat) para Modelos y el selector rápido del chat.
import test from 'node:test'
import assert from 'node:assert/strict'
import { agrupar, classOf, CLASS_ORDER, CLASS_SHORT } from '../src/lib/modelClass.js'

test('agrupa por clase en orden fijo y sin grupos vacíos', () => {
  const g = agrupar(['a', 'b', 'c', 'd'], { a: { class: 'solo_chat' }, b: { class: 'adaptado' }, d: 'compatible' })
  assert.deepEqual(g, [{ cls: 'adaptado', names: ['b'] }, { cls: 'compatible', names: ['c', 'd'] }, { cls: 'solo_chat', names: ['a'] }])
  assert.deepEqual(agrupar([], {}), [])
})

test('sin clase conocida = compatible; claves cortas para las 3 clases', () => {
  assert.equal(classOf({}, 'x'), 'compatible')
  assert.equal(classOf({ x: { class: 'raro' } }, 'x'), 'compatible')
  assert.deepEqual(CLASS_ORDER.map(c => CLASS_SHORT[c]), ['mc.s_adaptado', 'mc.s_compatible', 'mc.s_solo_chat'])
})
