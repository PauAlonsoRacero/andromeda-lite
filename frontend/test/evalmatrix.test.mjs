import test from 'node:test'
import assert from 'node:assert/strict'
import { cellView, runSummary, groupByCategory, parseReport } from '../src/widgets/evalmatrix.js'

test('celdas: símbolo + nota, regresión marcada, hueco vacío', () => {
  assert.deepEqual(cellView({ status: 'pass', score: 5, regression: false }), { mark: '✓', state: 'pass', text: '5', regression: false })
  assert.deepEqual(cellView({ status: 'fail', score: 2, regression: true }), { mark: '↓✗', state: 'fail', text: '2', regression: true })
  assert.deepEqual(cellView({ status: 'unjudged', score: 0 }), { mark: '○', state: 'unjudged', text: '', regression: false })
  assert.equal(cellView(null).state, 'none')
})
test('resumen de ejecución', () => {
  assert.deepEqual(runSummary({ id: 3, label: 'v2', pass: 3, fail: 1, unjudged: 2, pass_rate: 75 }), { label: 'v2', rate: 75, judged: 4, unjudged: 2 })
  assert.equal(runSummary({ id: 3, model: 'qwen' }).label, 'qwen')
  assert.equal(runSummary({ id: 9 }).label, '#9')
})
test('agrupa por categoría', () => {
  const g = groupByCategory([{ id: 'a', category: 'x' }, { id: 'b', category: 'x' }, { id: 'c', category: 'y' }])
  assert.deepEqual(g.map(x => [x.category, x.cases.length]), [['x', 2], ['y', 1]])
})
test('parseReport rechaza lo que no es un informe', () => {
  assert.equal(parseReport('no json').error, 'json')
  assert.equal(parseReport('{"results":[]}').error, 'shape')
  assert.equal(parseReport('[1]').error, 'shape')
  assert.equal(parseReport('x'.repeat(10), 5).error, 'size')
  assert.ok(parseReport('{"results":[{"id":"a","score":3}]}').report)
})
