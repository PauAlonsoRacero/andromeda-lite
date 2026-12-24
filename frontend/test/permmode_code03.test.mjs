import test from 'node:test'
import assert from 'node:assert/strict'
import { normalize, cycle, labelKey, descKey, writesAllowed } from '../src/services/permmode.js'

test('normalize: lo desconocido cae a ask y accept se acepta como alias', () => {
  assert.equal(normalize('plan'), 'plan')
  assert.equal(normalize('accept'), 'accept_edits')
  assert.equal(normalize('bypass'), 'ask')
  assert.equal(normalize(undefined), 'ask')
})
test('cycle: Shift+Tab avanza y Mayús+Shift+Tab retrocede, con vuelta', () => {
  assert.equal(cycle('ask'), 'accept_edits')
  assert.equal(cycle('accept_edits'), 'auto')
  assert.equal(cycle('plan'), 'ask')
  assert.equal(cycle('ask', -1), 'plan')
})
test('claves de texto y escritura', () => {
  assert.equal(labelKey('accept_edits'), 'code.perm_accept')
  assert.equal(descKey('plan'), 'code.perm_plan_d')
  assert.equal(writesAllowed('plan'), false)
  assert.equal(writesAllowed('ask'), true)
})
