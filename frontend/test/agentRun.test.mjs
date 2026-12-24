import { test } from 'node:test'
import assert from 'node:assert/strict'
import { emptyRun, applyEvents, toolKind, stepTarget, planProgress, toolCounts } from '../src/services/agentRun.js'

test('toolKind agrupa por familia', () => {
  assert.equal(toolKind('fetch_url'), 'web')
  assert.equal(toolKind('memory_search'), 'memory')
  assert.equal(toolKind('write_file'), 'write')
  assert.equal(toolKind('read_file'), 'files')
  assert.equal(toolKind('update_plan'), 'plan')
})
test('un evento tool añade un paso con su objetivo', () => {
  const r = applyEvents(emptyRun(), [{ type: 'tool', name: 'read_file', args: { path: 'a/b.md' }, ok: true, result: 'x' }], 1)
  assert.equal(r.steps.length, 1); assert.equal(r.next, 1)
  assert.equal(stepTarget(r.steps[0]), 'a/b.md')
})
test('update_plan rellena el plan en vivo y calcula el progreso', () => {
  const r = applyEvents(emptyRun(), [{ type: 'tool', name: 'update_plan', ok: true,
    args: { items: [{ text: 'Leer', status: 'done' }, { text: 'Escribir', status: 'in_progress' }, 'Probar'] } }])
  assert.deepEqual(r.plan.map(i => i.status), ['done', 'in_progress', 'pending'])
  assert.deepEqual(planProgress(r.plan), { done: 1, total: 3, current: 2 })
})
test('una aprobación pendiente se retira cuando llega el resultado de esa herramienta', () => {
  let r = applyEvents(emptyRun(), [{ type: 'approval', id: 'a1', name: 'write_file', args: { path: 'x' }, preview: '+hola' }])
  assert.equal(r.approvals.length, 1)
  r = applyEvents(r, [{ type: 'approval', id: 'a1', name: 'write_file', args: { path: 'x' } }])   // duplicado en el sondeo
  assert.equal(r.approvals.length, 1)
  r = applyEvents(r, [{ type: 'tool', name: 'write_file', args: { path: 'x' }, ok: true }])
  assert.equal(r.approvals.length, 0)
})
test('un paso denegado queda marcado como error', () => {
  const r = applyEvents(emptyRun(), [{ type: 'tool', name: 'delete', args: {}, ok: false, result: 'denegado: x' }])
  assert.equal(r.steps[0].ok, false)
})
test('toolCounts ignora el plan', () => {
  const r = applyEvents(emptyRun(), [
    { type: 'tool', name: 'update_plan', ok: true, args: { items: ['a'] } },
    { type: 'tool', name: 'read_file', args: {}, ok: true }, { type: 'tool', name: 'fetch_url', args: {}, ok: true },
    { type: 'tool', name: 'read_file', args: {}, ok: true }])
  assert.deepEqual(toolCounts(r.steps), { files: 2, web: 1 })
})
test('applyEvents no muta el estado anterior', () => {
  const a = emptyRun(); const b = applyEvents(a, [{ type: 'tool', name: 'read_file', args: {}, ok: true }])
  assert.equal(a.steps.length, 0); assert.equal(b.steps.length, 1)
})

test('compacted y compaction_limit llegan al estado como aviso', async () => {
  const { applyEvents, emptyRun } = await import('../src/services/agentRun.js')
  let r = applyEvents(emptyRun(), [{ type: 'compacted', summarized: 12, facts: true }, { type: 'compacted', summarized: 20, facts: false }])
  assert.deepEqual(r.compaction, { n: 2, limit: false, facts: true, summarized: 20 })
  r = applyEvents(r, [{ type: 'compaction_limit', compactions: 3 }])
  assert.equal(r.compaction.limit, true)
  assert.equal(applyEvents(emptyRun(), []).compaction, null)
})

test('query_data es de la familia «data» y su SQL se ve como argumento', async () => {
  const { toolKind, stepTarget } = await import('../src/services/agentRun.js')
  assert.equal(toolKind('query_data'), 'data')
  assert.equal(stepTarget({ args: { path: 'ventas.csv', sql: 'SELECT 1' } }), 'ventas.csv')
})
test('claim_unverified se acumula sin duplicados y no toca los pasos', () => {
  const ev = { type: 'claim_unverified', kind: 'create', text: 'He creado a.md', obj: 'a.md', retry: 'Hazlo ahora' }
  let r = applyEvents(emptyRun(), [ev, ev])
  assert.equal(r.claims.length, 1); assert.equal(r.claims[0].retry, 'Hazlo ahora'); assert.equal(r.steps.length, 0)
  r = applyEvents(r, [{ type: 'tool', name: 'write_file', args: { path: 'a.md' }, ok: true }])
  assert.equal(r.claims.length, 1)
})

test('output_created añade la tarjeta y no la duplica al repetir la ruta', () => {
  const r = applyEvents(emptyRun(), [
    { type: 'output_created', path: 'outputs/a.docx', format: 'docx', size: 2048 },
    { type: 'output_created', path: 'outputs/a.docx', format: 'docx', size: 4096 },
    { type: 'output_created', path: 'outputs/b.xlsx', format: 'xlsx', size: 10 }])
  assert.deepEqual(r.outputs.map(o => o.path), ['outputs/a.docx', 'outputs/b.xlsx'])
  assert.equal(r.outputs[0].size, 4096)
})

test('tool_start marca lo que hace AHORA y se limpia al llegar el resultado, el texto o una aprobación', () => {
  let r = applyEvents(emptyRun(), [{ type: 'tool_start', name: 'write_file', target: 'index.html' }], 1)
  assert.deepEqual(r.activity, { name: 'write_file', kind: 'write', target: 'index.html' })
  r = applyEvents(r, [{ type: 'tool', name: 'write_file', args: { path: 'index.html' }, ok: true, result: 'Creado' }], 2)
  assert.equal(r.activity, null)
  r = applyEvents(r, [{ type: 'tool_start', name: 'web_search', target: 'precio' }], 3)
  assert.equal(r.activity.kind, 'web')
  r = applyEvents(r, [{ type: 'assistant_delta', text: 'Hola' }], 4)
  assert.equal(r.activity, null); assert.equal(r.live, 'Hola')
  r = applyEvents(applyEvents(r, [{ type: 'tool_start', name: 'delete', target: 'x' }], 5), [{ type: 'approval', id: 'a', name: 'delete', args: {} }], 6)
  assert.equal(r.activity, null)
})
test('las herramientas de memoria y la búsqueda web tienen su familia', () => {
  assert.equal(toolKind('memory_edit'), 'memory'); assert.equal(toolKind('memory_forget'), 'memory'); assert.equal(toolKind('web_search'), 'web')
})
test('NEW-119: el evento context guarda el desglose por capa (solo cifras)', () => {
  const r = applyEvents(emptyRun(), [{ type: 'context', used: 30, num_ctx: 100, free: 50, reserve: 20,
    layers: [{ name: 'system', tokens: 10, trimmed: false }, { name: 'history', tokens: 20, trimmed: true, content: 'x' }] }])
  assert.equal(r.context.layers.reduce((a, l) => a + l.tokens, 0), r.context.used)
  assert.deepEqual(Object.keys(r.context.layers[1]).sort(), ['name', 'tokens', 'trimmed'])
  assert.equal(applyEvents(emptyRun(), [{ type: 'context', used: 1, num_ctx: 2, free: 1 }]).context.layers.length, 0)
})

// AME-033: reductor idempotente, cursor monótono y clasificación con fallback 'unknown'.
test('toolKind: herramientas desconocidas (MCP, skills) son unknown, no files', () => {
  assert.equal(toolKind('mcp__github__create_issue'), 'unknown')
  assert.equal(toolKind('use_skill'), 'unknown')
  assert.equal(toolKind('list_dir'), 'files')
  assert.equal(toolKind('read_file'), 'files')
})
test('applyEvents es idempotente: repetir o llegar tarde el mismo sondeo no duplica pasos', () => {
  const ev = [{ type: 'tool', name: 'read_file', args: { path: 'a' }, ok: true }, { type: 'warning', text: 'w' }]
  const r1 = applyEvents(emptyRun(), ev, 2)
  const r2 = applyEvents(r1, ev, 2)
  assert.equal(r2, r1)
  const r3 = applyEvents(r1, ev, 1)           // cursor hacia atrás: se ignora
  assert.equal(r3.next, 2); assert.equal(r3.steps.length, 1); assert.equal(r3.warnings.length, 1)
})
test('applyEvents deduplica por seq e id y no copia arrays si no hay eventos', () => {
  const r1 = applyEvents(emptyRun(), [{ type: 'tool', id: 't1', seq: 1, name: 'read_file', args: {} }], 1)
  const r2 = applyEvents(r1, [{ type: 'tool', id: 't1', seq: 5, name: 'read_file', args: {} }, { type: 'tool', id: 't2', seq: 1, name: 'x', args: {} }], 3)
  assert.equal(r2.steps.length, 1)
  const r3 = applyEvents(r2, [], 4)
  assert.equal(r3.steps, r2.steps); assert.equal(r3.next, 4)
})
test('applyEvents no muta el estado anterior', () => {
  const r0 = emptyRun()
  const r1 = applyEvents(r0, [{ type: 'tool', name: 'read_file', args: {} }, { type: 'approval', id: 'a', name: 'write_file' }], 2)
  assert.equal(r0.steps.length, 0); assert.equal(r0.approvals.length, 0)
  assert.equal(r1.approvals[0].state, 'pending')
})
