import test from 'node:test'
import assert from 'node:assert/strict'
import { estimateBody, shouldWarn, warningParts, measureBody } from '../src/services/cachePenalty.js'

test('estimateBody: tokens conocidos o mensajes limpios', () => {
  assert.deepEqual(estimateBody({ from: 'a', to: 'b', promptTokens: 900, targetLoaded: false }), { from_model: 'a', to_model: 'b', target_loaded: false, prompt_tokens: 900 })
  const b = estimateBody({ from: 'a', to: 'b', messages: [{ role: 'user', content: 'x', id: 1 }, { role: 'assistant', content: 'y', streaming: true }] })
  assert.deepEqual(b.messages, [{ role: 'user', content: 'x' }]); assert.equal(b.target_loaded, null)
})
test('shouldWarn / warningParts: no avisa si no aplica o es despreciable; sin medida solo tokens', () => {
  assert.equal(shouldWarn({ applies: false }), false); assert.equal(warningParts({ applies: true, notify: false }), null)
  const m = warningParts({ applies: true, basis: 'measured', seconds: 19.2, reprocess_tokens: 6000, load_seconds: 4.2 })
  assert.equal(m.key, 'pmn.cp_warn_measured'); assert.equal(m.params.seconds, 19.2)
  const u = warningParts({ applies: true, basis: 'unmeasured', seconds: null, reprocess_tokens: 6000, load_unknown: true })
  assert.equal(u.key, 'pmn.cp_warn_unmeasured'); assert.equal(u.params.seconds, null); assert.equal(u.loadUnknown, true)
})
test('measureBody: solo cifras del meter', () => {
  assert.deepEqual(measureBody({ seconds: 1 }, { prompt_eval_count: 5, prompt_eval_ms: 7, load_ms: 1, otro: 'x' }).first_turn, { prompt_eval_count: 5, prompt_eval_ms: 7, load_ms: 1 })
})
