import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { blankStep, allIds, toDefinition, fromDefinition, localProblems, move, removeAt, insertAt, sampleInputs, adviceKey, stepToDef }
  from '../src/services/workflows.js'
import { construirVisual } from './fixtures/new52_visual.mjs'

const TEXTO = JSON.parse(readFileSync(new URL('../../tests/fixtures/new52_flujo_texto.json', import.meta.url)))

test('NEW-52: el flujo construido en el editor es EXACTAMENTE su definición textual', () => {
  assert.deepEqual(construirVisual(), TEXTO)
})
test('NEW-52: texto → editor → texto no pierde nada (mismo formato versionado)', () => {
  const m = fromDefinition(TEXTO)
  assert.deepEqual(toDefinition(m.meta, m.inputs, m.nodes, m.result), TEXTO)
  const par = { ...TEXTO, steps: [...TEXTO.steps, { id: 'p1', type: 'parallel', branches: [[{ id: 'x1', type: 'agent', prompt: 'a' }], [{ id: 'x2', type: 'agent', prompt: 'b' }]] },
    { id: 'l1', type: 'loop', over: '{{inputs.nota}}', as: 'f', max_iter: 5, steps: [{ id: 'x3', type: 'agent', prompt: '{{f}}' }] }] }
  const m2 = fromDefinition(par)
  assert.deepEqual(toDefinition(m2.meta, m2.inputs, m2.nodes, m2.result), par)
})
test('NEW-52: ids libres, también anidados, y paralelo válido de entrada', () => {
  const nodes = [blankStep('tool'), blankStep('agent')]
  const p = blankStep('parallel', allIds(nodes))
  assert.equal(new Set(allIds([...nodes, p])).size, allIds([...nodes, p]).length)
  assert.deepEqual(localProblems(toDefinition({ id: 'w' }, [], [{ ...p, branches: p.branches.map(b => b.map(n => ({ ...n, prompt: 'x' }))) }], [])), [])
})
test('NEW-52: validación inmediata con los códigos del servidor', () => {
  const malos = [{ id: 't1', type: 'tool', tool: '', args: [] }, { id: 't1', type: 'agent', prompt: '' },
    { id: 'l1', type: 'loop', over: '', as: 'i', max_iter: 500, steps: [] }, { id: 'p1', type: 'parallel', branches: [[blankStep('agent')]] }]
  const codes = localProblems(toDefinition({ id: 'w' }, [], malos, [])).map(p => p.code)
  for (const c of ['missing_field', 'dup_id', 'loop_unbounded', 'bad_branches']) assert.ok(codes.includes(c), c)
  assert.deepEqual(localProblems(toDefinition({ id: 'w' }, [], [], [])).map(p => p.code), ['no_steps'])
})
test('NEW-52: operaciones de lista, entradas de ejemplo y consejo de ahorro', () => {
  assert.deepEqual(move([1, 2, 3], 0, -1), [1, 2, 3])
  assert.deepEqual(move([1, 2, 3], 0, 1), [2, 1, 3])
  assert.deepEqual(removeAt([1, 2, 3], 1), [1, 3])
  assert.deepEqual(insertAt([1, 3], 1, 2), [1, 2, 3])
  assert.deepEqual(sampleInputs([{ name: 'a', type: 'boolean' }, { name: 'b', type: 'array' }]), { a: false, b: [] })
  assert.equal(adviceKey('do_not_promote'), 'wf.adv_do_not_promote')
  assert.equal(adviceKey('raro'), 'wf.adv_insufficient_data')
  assert.deepEqual(stepToDef({ id: 'c', type: 'condition', cond: { left: 'x', op: 'empty', right: 'z' }, then: [], else: [] }).if, { left: 'x', op: 'empty' })
})
test('NEW-52: campos de texto del editor (argumentos, entradas) y rutas anidadas', async () => {
  const { parseLines, formatLines, parseInputs, formatInputs, getAt } = await import('../src/services/workflows.js')
  const rows = parseLines('path={{inputs.nota}}\ncontent = a=b\nsin igual')
  assert.deepEqual(rows, [{ k: 'path', v: '{{inputs.nota}}' }, { k: 'content', v: 'a=b' }])
  assert.equal(formatLines(rows), 'path={{inputs.nota}}\ncontent=a=b')
  const ins = parseInputs('nota:string\nurgente:boolean?\nraro:xyz\n')
  assert.deepEqual(ins, [{ name: 'nota', type: 'string', required: true }, { name: 'urgente', type: 'boolean', required: false },
    { name: 'raro', type: 'string', required: true }])
  assert.equal(formatInputs(ins.slice(0, 2)), 'nota:string\nurgente:boolean?')
  const m = fromDefinition(TEXTO)
  assert.equal(getAt(m, ['nodes', 1, 'then', 0]).id, 'ap1')
})
