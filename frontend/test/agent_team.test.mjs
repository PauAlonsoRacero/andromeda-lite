import test from 'node:test'
import assert from 'node:assert/strict'
import { applyEvents, emptyRun } from '../src/services/agentRun.js'
import { isOver, showsReport, stepsOf, teamMeta } from '../src/services/agentTeam.js'
import { codeJobOptions } from '../src/widgets/codeMode.js'

const plan = { type: 'orchestration', tasks: [{ id: 't1', agent: 'explorador', title: 'Localizar', after: [] }, { id: 't2', agent: 'programador', title: 'Corregir', after: ['t1'] }] }
const ev = (task_id, e) => ({ type: 'agent_event', task_id, ev: e })

test('el reparto crea una tarjeta por agente y cada paso queda en la suya', () => {
  let r = applyEvents(emptyRun(), [plan, { type: 'agent_start', task_id: 't1', agent: 'explorador', title: 'Localizar' },
    ev('t1', { type: 'tool_start', name: 'read_file', target: 'a.py' })], 3)
  assert.deepEqual(r.team.map(a => a.state), ['running', 'queued'])
  assert.equal(r.team[0].activity.name, 'read_file')
  assert.equal(r.activity, null)
  r = applyEvents(r, [ev('t1', { type: 'tool', id: 1, name: 'read_file', args: { path: 'a.py' }, ok: true, result: 'x' }),
    { type: 'agent_done', task_id: 't1', state: 'done', ms: 900, report: 'está en a.py' },
    { type: 'agent_start', task_id: 't2', agent: 'programador' }, ev('t2', { type: 'assistant', text: 'Lo corrijo', calls: 1 }),
    ev('t2', { type: 'tool', id: 1, name: 'edit_file', args: { path: 'a.py' }, ok: true, result: '' })], 8)
  assert.deepEqual(r.steps.map(s => [s.agent, s.name, s.n]), [['t1', 'read_file', 1], ['t2', 'edit_file', 2]])   // el id se repite entre agentes: no se pierde
  assert.equal(r.steps[1].say, 'Lo corrijo')
  assert.equal(stepsOf(r.steps, 't2').length, 1)
  assert.equal(r.team[0].report, 'está en a.py')
  assert.equal(r.live, '')
})

test('el texto de un agente no se cuela en la respuesta del chat', () => {
  const r = applyEvents(emptyRun(), [plan, ev('t2', { type: 'assistant_delta', text: 'hola' }), ev('t2', { type: 'warning', text: 'x' })], 2)
  assert.equal(r.live, '')
  assert.equal(r.team[1].live, 'hola')
  assert.deepEqual(r.warnings, [])
})

test('ampliar el reparto conserva lo hecho', () => {
  let r = applyEvents(emptyRun(), [plan, { type: 'agent_done', task_id: 't1', state: 'done' }], 2)
  r = applyEvents(r, [{ type: 'orchestration', tasks: [...plan.tasks, { id: 't3', agent: 'revisor', title: '' }] }, { type: 'orchestration', add: true, tasks: [{ id: 'x1', agent: 'programador', title: 'más' }] }], 4)
  assert.deepEqual(r.team.map(a => [a.id, a.state]), [['t1', 'done'], ['t2', 'queued'], ['t3', 'queued'], ['x1', 'queued']])
})

test('una aprobación de un agente sale arriba y se retira al ejecutarse', () => {
  let r = applyEvents(emptyRun(), [plan, { type: 'approval', id: 'f', name: 'edit_file', args: { path: 'a' }, agent: 'programador', task_id: 't2' }], 2)
  assert.equal(r.approvals[0].agent, 'programador')
  r = applyEvents(r, [ev('t2', { type: 'tool', name: 'edit_file', args: { path: 'a' }, ok: true })], 3)
  assert.equal(r.approvals.length, 0)
})

test('lo que se guarda: sin texto en vivo, y lo que no acabó consta como detenido', () => {
  const m = teamMeta([{ id: 't1', agent: 'explorador', title: 'a', state: 'done', report: 'r', live: 'x', ms: 5 }, { id: 't2', agent: 'programador', title: 'b', state: 'running', live: 'x' }])
  assert.deepEqual(m.map(a => a.state), ['done', 'cancelled'])
  assert.ok(!JSON.stringify(m).includes('live'))
  assert.ok(isOver(m[1]))
  assert.equal(showsReport([m[0]], m[0]), false)      // con un solo agente el informe ya es la respuesta
  assert.equal(showsReport(m, m[0]), true)
})

test('Code pide el reparto salvo en modo plan o si se apaga', () => {
  const base = { on: true, folderId: 'f' }
  assert.equal(codeJobOptions(base).orchestrate, true)
  assert.equal(codeJobOptions({ ...base, agents: false }).orchestrate, undefined)
  assert.equal(codeJobOptions({ ...base, permission: 'plan' }).orchestrate, undefined)
})
