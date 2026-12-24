import test from 'node:test'
import assert from 'node:assert/strict'
import { applyEvents, emptyRun } from '../src/services/agentRun.js'

test('el evento stopped conserva el estado para continuar', () => {
  const r = applyEvents(emptyRun(), [{ type: 'stopped', reason: 'rounds', detail: '', resume: { prompt: 'Continúa', done: 1, total: 3 } }], 1)
  assert.equal(r.stop.reason, 'rounds')
  assert.equal(r.stop.resume.prompt, 'Continúa')
})
test('un corte sin estado (bucle) no ofrece continuar', () => {
  const r = applyEvents(emptyRun(), [{ type: 'stopped', reason: 'loop', detail: 'x', resume: null }], 1)
  assert.equal(r.stop.resume, null)
})
