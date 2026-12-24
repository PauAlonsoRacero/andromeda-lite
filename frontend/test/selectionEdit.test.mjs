import test from 'node:test'
import assert from 'node:assert/strict'
import { usableSelection, buildSelectionPrompt, SEL_MAX } from '../src/widgets/selectionEdit.js'

test('usableSelection: ni vacía ni diminuta ni enorme', () => {
  assert.equal(usableSelection('  a '), false)
  assert.equal(usableSelection('hola'), true)
  assert.equal(usableSelection('x'.repeat(SEL_MAX)), true)
  assert.equal(usableSelection('x'.repeat(SEL_MAX + 1)), false)
  assert.equal(usableSelection(null), false)
})
test('buildSelectionPrompt: inserta fragmento y orden sin interpretar patrones de replace', () => {
  const tpl = 'Fragmento:\n"""{frag}"""\nCambio: {inst}'
  assert.equal(buildSelectionPrompt(tpl, ' costó $& y $1 ', 'hazlo corto'), 'Fragmento:\n"""costó $& y $1"""\nCambio: hazlo corto')
  assert.equal(buildSelectionPrompt(tpl, 'algo', '   '), null)
  assert.equal(buildSelectionPrompt(tpl, '', 'x'), null)
})
