import test from 'node:test'
import assert from 'node:assert/strict'
import { lineageRows } from '../src/widgets/lineage.js'

test('sin metadatos no inventa nada', () => {
  assert.deepEqual(lineageRows(null), [])
  assert.deepEqual(lineageRows({}), [])
  assert.deepEqual(lineageRows({ models_used: 'x', rag_sources: 'y', file_actions: 3 }), [])
})
test('lista solo lo guardado, sin duplicados y con tope', () => {
  const rows = lineageRows({
    models_used: { a: 'qwen3:4b', b: 'qwen3:4b', c: 'llama3' }, strategy_used: 'single', skill_used: 'pdf',
    rag_sources: ['d1', 'd2', 'd3', 'd4', 'd5', 'd6', 'd7', 'd8'], memories_used: [1, 2],
    file_actions: [{ path: 'a.txt' }, { dst: 'b.txt' }, {}], agent_steps: [{ name: 'read_file', kind: 'read', args: { path: 'a.txt' }, ok: true }, { name: 'read_file', kind: 'read', args: { path: 'c.txt' }, ok: false }, { name: 'plan', kind: 'plan' }],
    latency_ms: 1234.6, ab_experiment: 'exp', ab_variant: 'B', request_id: 'abcdefghijklmnop',
  })
  const o = Object.fromEntries(rows.map(r => [r.key, r.value]))
  assert.equal(o.model, 'qwen3:4b, llama3')
  assert.equal(o.rag, 'd1, d2, d3, d4, d5, d6 +2')
  assert.equal(o.memories, '2')
  assert.equal(o.files, 'a.txt, b.txt')   // c.txt falló: no cuenta como tocado
  assert.equal(o.tools, '2 · read_file')
  assert.equal(o.latency, '1235 ms')
  assert.equal(o.variant, 'exp · B')
  assert.equal(o.request, 'abcdefghijkl')
})
