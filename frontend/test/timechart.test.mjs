import test from 'node:test'
import assert from 'node:assert/strict'
import { delta, niceMax, nearestIndex, tickIndexes, timeLabel, topRows } from '../src/widgets/timechart.js'

test('niceMax: siguiente número redondo, nunca por debajo del dato', () => {
  assert.equal(niceMax(0), 1)
  assert.equal(niceMax(3), 3)
  assert.equal(niceMax(17), 20)
  assert.equal(niceMax(61234), 80000)
  for (const v of [0.3, 0.07, 7, 99, 101, 1234567]) assert.ok(niceMax(v) >= v, String(v))
})
test('nearestIndex y tickIndexes', () => {
  assert.equal(nearestIndex(5, []), null)
  assert.equal(nearestIndex(-50, [0, 10, 20]), 0)
  assert.equal(nearestIndex(16, [0, 10, 20]), 2)
  assert.deepEqual(tickIndexes(7, 700), [0, 1, 2, 3, 4, 5, 6])
  assert.ok(tickIndexes(30, 320).length <= 5)
  assert.deepEqual(tickIndexes(0, 320), [])
})
test('timeLabel: hora o día en el idioma pedido', () => {
  const ts = new Date(2026, 11, 22, 14, 0).getTime() / 1000
  assert.equal(timeLabel(ts, 'hour', 'es'), '14:00')
  assert.match(timeLabel(ts, 'day', 'es'), /22 dic/)
})
test('topRows: ordena, recorta y cuenta el resto', () => {
  const r = topRows([1, 9, 3, 4, 5, 6, 7].map(n => ({ n })), x => x.n)
  assert.deepEqual(r.rows.map(x => x.n), [9, 7, 6, 5, 4])
  assert.equal(r.rows[0].pct, 100)
  assert.equal(r.rest, 2)
  assert.equal(topRows(undefined, x => x).rows.length, 0)
})
test('delta: compara con el periodo anterior y solo da tono a los cambios claros', () => {
  assert.deepEqual(delta(120, 100), { text: '+20 %', tone: '' })
  assert.deepEqual(delta(80, 100, -1), { text: '−20 %', tone: 'good' })
  assert.deepEqual(delta(80, 100, 1), { text: '−20 %', tone: 'bad' })
  assert.deepEqual(delta(104, 100, -1), { text: '+4.0 %', tone: '' })
  assert.deepEqual(delta(94, 100, 1, true), { text: '−6.0 pp', tone: 'bad' })
  assert.equal(delta(5, 0), null)
  assert.equal(delta(null, 3), null)
  assert.equal(delta(3, undefined), null)
})
