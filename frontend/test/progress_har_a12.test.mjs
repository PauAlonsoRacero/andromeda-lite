// HAR-A12: los pasos automáticos usan los step_id del backend; el evento específico y el genérico de un paso son una sola fila.
import test from 'node:test'
import assert from 'node:assert/strict'
import { autoSteps } from '../src/services/progress.js'

test('un step_id = una fila; los ids del backend se conservan', () => {
  const src = [
    { seq: 1, type: 'tool_call_finished', p: { name: 'read_file', ok: false, specific: true, step_id: 'r-s1', target: 'a.txt' } },
    { seq: 2, type: 'file_read', p: { path: 'b.txt', step_id: 'r-s2', plan_item: 0 } },
    { seq: 3, type: 'tool_call_finished', p: { name: 'read_file', ok: true, specific: false, step_id: 'r-s2' } },
  ]
  const steps = autoSteps(src, { runActive: false, closed: 'done' })
  assert.equal(steps.length, 2)
  assert.deepEqual(steps.map(s => s.id), ['r-s1', 'r-s2'])
  assert.equal(steps[1].planItem, 0)
})

test('agrupados conservan todos sus step_id', () => {
  const src = [1, 2, 3].map(i => ({ seq: i, type: 'file_write', p: { path: 'index.html', step_id: `r-s${i}` } }))
  const [g] = autoSteps(src, { runActive: false, closed: 'done' })
  assert.deepEqual(g.stepIds, ['r-s1', 'r-s2', 'r-s3'])
  assert.match(g.text, /\(3\)$/)
})

test('sin step_id (eventos antiguos) sigue igual', () => {
  const src = [{ seq: 5, type: 'file_read', p: { path: 'x' } }]
  assert.equal(autoSteps(src, { runActive: false, closed: 'done' })[0].id, 'a5')
})
