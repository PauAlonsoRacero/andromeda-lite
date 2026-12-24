import test from 'node:test'
import assert from 'node:assert/strict'
import { whyKey, termsText, excludeBody } from '../src/services/skillchip.js'

test('whyKey y termsText', () => {
  assert.equal(whyKey({ reason: 'explicit' }), 'skill.why_explicit')
  assert.equal(whyKey({ reason: 'match' }), 'skill.why_match')
  assert.equal(termsText({ terms: ['pull', 'request'] }), 'pull, request')
  assert.equal(termsText({}), '')
})
test('excludeBody sanea el id de conversación', () => {
  assert.deepEqual(excludeBody('a b/c', 'code-review'), { scope: 'session:a_b_c', skill: 'code-review', excluded: true })
  assert.equal(excludeBody('', 'x').scope, 'session:agent')
})
