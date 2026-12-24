import test from 'node:test'
import assert from 'node:assert/strict'
import { layoutSpans, describeSpan, runSummary, toolState, barWidths } from '../src/widgets/agent.js'

const spans = [
  { kind: 'llm', name: 'm', start_ms: 0, ms: 800, ok: true },
  { kind: 'tool', name: 'read_file', start_ms: 800, ms: 2, ok: true },
  { kind: 'tool', name: 'run_command', start_ms: 802, ms: 300, ok: false },
  { kind: 'tool', name: 'write_file', start_ms: 1100, ms: 0, ok: false, denied: true },
]
test('la cascada coloca cada paso en % del turno y nunca se sale del carril', () => {
  const l = layoutSpans(spans, 1102)   // el último paso termina en 1102 ms
  assert.equal(l[0].left, 0)
  assert.ok(Math.abs(l[0].width - (800 / 1102) * 100) < 1e-9)
  for (const s of l) assert.ok(s.left >= 0 && s.left + s.width <= 100.0001, s.name)
  assert.ok(l[1].width >= 0.8, 'un paso de 2 ms sigue visible')
  assert.deepEqual(l.map(s => s.state), ['ok', 'ok', 'error', 'denied'])
})
test('si el total declarado es menor que el último paso, manda el último paso', () => {
  const l = layoutSpans(spans, 10)
  assert.ok(l.every(s => s.left + s.width <= 100.0001))
})
test('sin pasos no falla', () => { assert.deepEqual(layoutSpans([], 0), []); assert.deepEqual(layoutSpans(null, 5), []) })
test('la denegación no cuenta como error y el resumen separa modelo y herramientas', () => {
  const r = runSummary(spans, 1100)
  assert.equal(r.errors, 1); assert.equal(r.denied, 1)
  assert.equal(r.llm, 800); assert.equal(r.tools, 302)
})
test('el texto accesible no depende del color', () => {
  assert.match(describeSpan(layoutSpans(spans, 1100)[2]), /Herramienta run_command.*con error/)
  assert.match(describeSpan(layoutSpans(spans, 1100)[3]), /denegado/)
})
test('estado por tasa de error: con pocas muestras no se juzga', () => {
  assert.equal(toolState({ error_rate: 50, low_sample: true }), 'none')
  assert.equal(toolState({ error_rate: null }), 'none')
  assert.equal(toolState({ error_rate: 0, low_sample: false }), 'ok')
  assert.equal(toolState({ error_rate: 10, low_sample: false }), 'warn')
  assert.equal(toolState({ error_rate: 30, low_sample: false }), 'bad')
})
test('barras de llamadas relativas a la más usada', () => {
  const b = barWidths([{ calls: 10 }, { calls: 5 }, { calls: 0 }, { calls: 1 }])
  assert.deepEqual(b.map(x => x.pct), [100, 50, 0, 10])
})
test('describeSpan usa las etiquetas que se le pasan (otros idiomas)', () => {
  const L = { model: 'Model', tool: 'Tool', starts: 'starts at', lasts: 'lasts', ok: 'ok', error: 'error', denied: 'denied' }
  assert.equal(describeSpan(layoutSpans(spans, 1102)[2], L), 'Tool run_command, starts at 802 ms, lasts 300 ms, error')
})
