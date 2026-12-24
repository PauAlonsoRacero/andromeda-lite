import { test } from 'node:test'
import assert from 'node:assert/strict'
import { meter, afterCompaction } from '../src/services/contextMeter.js'
import { strip, replay } from '../src/services/activity.js'

const ctx = (o = {}) => ({ model: 'gemma3:27b', num_ctx: 10000, input_estimated: 4100, evaluated_measured: 300, measured_at: 1, source: 'estimado+medido', ...o })

test('ventana desconocida o sin medir → desconocido, nunca 0', () => {
  assert.equal(meter(null).status, 'unknown')
  assert.equal(meter(ctx({ num_ctx: null })).status, 'unknown')
  assert.equal(meter(ctx({ input_estimated: 0 })).status, 'unknown')
  assert.equal(meter(ctx({ input_estimated: null })).ratio, undefined)
})

test('estimado con reserva de salida separada y evaluados aparte', () => {
  const m = meter(ctx())
  assert.equal(m.status, 'estimated')
  assert.equal(m.reserve_output, 1800)
  assert.equal(m.input, 4100)
  assert.equal(m.evaluated, 300)
  assert.ok(Math.abs(m.ratio - 4100 / 8200) < 1e-9)
  assert.equal(meter(ctx({ evaluated_measured: 0 })).evaluated, null)
})

test('cambio de modelo o de ventana → desactualizado; compactar también', () => {
  assert.equal(meter(ctx(), { currentModel: 'qwen3:8b' }).status, 'stale')
  assert.equal(meter(ctx(), { currentNumCtx: 4096 }).warn, 'changed')
  assert.equal(afterCompaction(meter(ctx())).warn, 'compacted')
  assert.equal(meter(ctx({ input_estimated: 7900 })).warn, 'near_full')
})

test('el medidor nunca toca el progreso de la tarea', () => {
  const evs = [{ run_id: 'r', seq: 1, type: 'run.started', payload: { kind: 'chat' } },
    { run_id: 'r', seq: 2, type: 'usage.updated', payload: { num_ctx: 10000, saturation: 0.99 } }]
  assert.equal(strip(replay(evs)).kind, 'indeterminate')
})
