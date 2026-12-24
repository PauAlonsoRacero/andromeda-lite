// ECO-07 — tarjeta de subagente en el hilo del agente: estados a partir de los eventos (sin tarea ni razonamiento del hijo).
import test from 'node:test'
import assert from 'node:assert/strict'
import { emptyRun, applyEvents } from '../src/services/agentRun.js'

const start = { type: 'subagent_start', name: 'explorador', tools: ['read_file', 'find_files'], max_iter: 6, max_tokens: 500 }

test('arranca en curso con herramientas y presupuesto', () => {
  const r = applyEvents(emptyRun(), [start])
  assert.deepEqual(r.subagents, [{ name: 'explorador', state: 'running', tools: ['read_file', 'find_files'], maxIter: 6, maxTokens: 500, ms: null, tokens: null, stop: '' }])
})

test('termina bien, mal o cancelado', () => {
  const ok = applyEvents(emptyRun(), [start, { type: 'subagent_done', name: 'explorador', ok: true, ms: 1200.4, tokens: 321, stop: '' }])
  assert.equal(ok.subagents[0].state, 'done'); assert.equal(ok.subagents[0].tokens, 321); assert.equal(ok.subagents[0].maxIter, 6)
  const mal = applyEvents(emptyRun(), [start, { type: 'subagent_done', name: 'explorador', ok: false, ms: 5, tokens: 1, stop: 'max_rounds' }])
  assert.equal(mal.subagents[0].state, 'failed'); assert.equal(mal.subagents[0].stop, 'max_rounds')
  const can = applyEvents(emptyRun(), [start, { type: 'subagent_done', name: 'explorador', ok: false, ms: 0, tokens: 0, stop: 'cancelled' }])
  assert.equal(can.subagents[0].state, 'cancelled')
})

test('dos lanzamientos seguidos del mismo perfil actualizan cada uno el suyo; un fin sin inicio no rompe', () => {
  const r = applyEvents(emptyRun(), [start, { type: 'subagent_done', name: 'explorador', ok: true, ms: 1, tokens: 1 }, start])
  assert.deepEqual(r.subagents.map(s => s.state), ['done', 'running'])
  assert.equal(applyEvents(emptyRun(), [{ type: 'subagent_done', name: 'x', ok: true, ms: 1, tokens: 2 }]).subagents[0].state, 'done')
})

test('no copia la tarea ni el resumen aunque el evento los traiga, y no muta el estado anterior', () => {
  const prev = emptyRun()
  const r = applyEvents(prev, [{ ...start, task: 'SECRETO', summary: 'PRIVADO' }])
  assert.ok(!JSON.stringify(r.subagents).includes('SECRETO') && !JSON.stringify(r.subagents).includes('PRIVADO'))
  assert.equal(prev.subagents.length, 0)
})

test('un resultado duplicado no borra el texto que ya transmite el agente', () => {
  const tool = {type:'tool', name:'subagent_run', id:0, ok:true}
  const prev = applyEvents(emptyRun(), [tool, {type:'assistant_delta', text:'Resumen'}], 1)
  const next = applyEvents(prev, [tool, {type:'assistant_delta', text:' final'}], 2)
  assert.equal(next.live,'Resumen final')
  assert.equal(next.steps,prev.steps)
  assert.equal(next.steps.length,1)
})

test('dos editores con el mismo nombre conservan sus propios resultados', () => {
  const events = [1, 2].map(part => ({ ...start, part, child_id: 'pair-' + part, name: 'editor' }))
  const first = applyEvents(emptyRun(), events)
  const next = applyEvents(first, [{ type: 'subagent_done', name: 'editor', child_id: 'pair-1', ok: true, tokens: 123 }])
  assert.deepEqual(next.subagents.map(s => [s.part, s.state]), [[1, 'done'], [2, 'running']])
  assert.equal(first.subagents[0].state, 'running')
})

test('cuatro propuestas mantienen la etapa y el identificador al terminar en distinto orden', () => {
  const starts = [2, 1, 4, 3].map(part => ({ ...start, name: 'editor', part, parts: 4, child_id: 'p' + part }))
  const r = applyEvents(emptyRun(), [...starts, { type: 'subagent_done', name: 'editor', child_id: 'p3', ok: true }])
  assert.deepEqual(r.subagents.map(s => s.parts), [4, 4, 4, 4])
  assert.deepEqual(r.subagents.filter(s => s.state === 'done').map(s => s.part), [3])
})

test('C3: el reintento de un editor del equipo reutiliza su tarjeta', () => {
  const ev = { type: 'subagent_start', name: 'editor', child_id: 'p-1', part: 1, parts: 4 }
  let r = applyEvents(emptyRun(), [ev, { type: 'subagent_done', name: 'editor', child_id: 'p-1', ok: true, ms: 5, tokens: 3, stop: '' }, ev])
  assert.equal(r.subagents.length, 1)
  assert.equal(r.subagents[0].state, 'running')
  assert.equal(r.subagents[0].retries, 1)
  r = applyEvents(r, [{ type: 'subagent_start', name: 'editor', child_id: 'p-2', part: 2, parts: 4 }])
  assert.equal(r.subagents.length, 2)
})
