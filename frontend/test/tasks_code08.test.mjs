import test from 'node:test'
import assert from 'node:assert/strict'
import { statusKey, budgetLabel, budgetFraction, sortTasks, canCancel, hasActive } from '../src/services/tasks.js'

test('statusKey: estados conocidos y fallback', () => {
  assert.equal(statusKey({ status: 'interrupted' }), 'interrupted')
  assert.equal(statusKey({ status: 'raro' }), 'running')
})
test('presupuesto: etiqueta y fracción acotada', () => {
  assert.equal(budgetLabel({ budget: { rounds: 3, max_rounds: 12 } }), '3/12')
  assert.equal(budgetLabel({ budget: { rounds: 3 } }), '3')
  assert.equal(budgetFraction({ budget: { rounds: 30, max_rounds: 12 } }), 1)
  assert.equal(budgetFraction({ budget: { rounds: 1 } }), null)
})
test('sortTasks: esperando aprobación primero, luego en curso, luego recientes', () => {
  const r = sortTasks([{ id: 'd', status: 'done', created: 9 }, { id: 'r', status: 'running', created: 1 }, { id: 'w', status: 'waiting_approval', created: 0 }, { id: 'r2', status: 'running', created: 5 }])
  assert.deepEqual(r.map(x => x.id), ['w', 'r2', 'r', 'd'])
})
test('cancelar solo si el servidor lo permite; interrumpidas no', () => {
  assert.equal(canCancel({ cancellable: true }), true)
  assert.equal(canCancel({ status: 'interrupted', cancellable: false }), false)
  assert.equal(hasActive([{ cancellable: false }]), false)
})
