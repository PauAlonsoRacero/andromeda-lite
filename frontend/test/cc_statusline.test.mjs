import test from 'node:test'
import assert from 'node:assert/strict'
import { buildSegments, formatLine, pickOrder, SEGMENTS } from '../src/services/statusline.js'

const ctx = { model: 'm1', num_ctx: 8192, input_estimated: 3000, measured_at: 1 }

test('cambiar de modelo o de modo cambia la línea al instante (función pura sobre las señales)', () => {
  const a = formatLine(buildSegments({ model: 'm1', mode: 'ask', context: ctx }))
  const b = formatLine(buildSegments({ model: 'm2', mode: 'plan', context: ctx }))
  assert.match(a, /^m1 · ask · ctx \d+%\*?$/)
  assert.match(b, /^m2 · plan · ctx \d+%\*$/)          // el contexto se midió con otro modelo: se marca como desactualizado (*)
})

test('lo que no se sabe no se pinta, y los segmentos desconocidos o repetidos se descartan', () => {
  assert.deepEqual(buildSegments({ model: 'm' }, ['model', 'context', 'speed', 'memory', 'script:rm', 'model']).map((s) => s.id), ['model'])
  assert.deepEqual(buildSegments({ tokPerSec: 0 }, ['speed']), [])
  assert.equal(buildSegments({ memoryBytes: 3 * 2 ** 30 }, ['memory'])[0].text, '3.0 GB')
  assert.equal(buildSegments({ startedAt: 1000 }, ['session_time'], { now: 1000 + 125 * 60000 })[0].text, '2h05')
})

test('la configuración mala vuelve a los segmentos por defecto', () => {
  assert.deepEqual(pickOrder(null), ['model', 'mode', 'context', 'speed'])
  assert.deepEqual(pickOrder({ segments: ['x', 'y'] }), ['model', 'mode', 'context', 'speed'])
  assert.deepEqual(pickOrder({ segments: ['memory', 'model'] }), ['memory', 'model'])
  assert.ok(SEGMENTS.includes('context'))
})
