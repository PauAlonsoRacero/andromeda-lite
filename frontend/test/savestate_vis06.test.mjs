import test from 'node:test'
import assert from 'node:assert/strict'
import { nextSave, lineDiff, SAVE_STATES } from '../src/services/savestate.js'

test('flujo normal: editar → guardar → guardado', () => {
  let s = 'saved'
  for (const e of ['edit', 'save', 'ok']) s = nextSave(s, e)
  assert.equal(s, 'saved')
})
test('un error no pierde cambios: vuelve a «sin guardar»', () => {
  assert.equal(nextSave('saving', 'error'), 'unsaved')
})
test('conflicto simulado: sobrescribir vuelve a guardar; descartar deja guardado', () => {
  const c = nextSave(nextSave('unsaved', 'save'), 'conflict')
  assert.equal(c, 'conflict')
  assert.equal(nextSave(c, 'edit'), 'conflict')          // seguir escribiendo no oculta el conflicto
  assert.equal(nextSave(c, 'overwrite'), 'saving')
  assert.equal(nextSave(c, 'discard'), 'saved')
  assert.deepEqual(SAVE_STATES, ['saved', 'unsaved', 'saving', 'conflict'])
})
test('comparar: diferencia por líneas', () => {
  const d = lineDiff(['a', 'b', 'c'], ['a', 'x', 'c'])
  assert.deepEqual(d.map(x => x.op + x.text), ['=a', '-b', '+x', '=c'])
})
