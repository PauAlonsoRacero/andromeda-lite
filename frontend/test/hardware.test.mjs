import test from 'node:test'
import assert from 'node:assert/strict'
import { gpuCards, formatHw, refreshInterval, HW_THRESHOLDS } from '../src/widgets/hardware.js'
import { thresholdState } from '../src/widgets/registry.js'

test('tarjetas de GPU: VRAM en % y GB; no disponible = null, no 0', () => {
  const c = gpuCards({ mem_used_mb: 8192, mem_total_mb: 16384, temp_c: 61, power_w: null, util_pct: 0 })
  assert.equal(c.find(x => x.id === 'vram').value, 50)
  assert.equal(c.find(x => x.id === 'vram').sub, '8.0 / 16.0 GB')
  assert.equal(c.find(x => x.id === 'power').value, null)
  assert.equal(c.find(x => x.id === 'util').value, 0)
  assert.deepEqual(gpuCards(null), [])
})
test('estados por umbral y valores ausentes', () => {
  assert.equal(thresholdState(96, HW_THRESHOLDS.vram), 'bad')
  assert.equal(thresholdState(85, HW_THRESHOLDS.vram), 'warn')
  assert.equal(thresholdState(50, HW_THRESHOLDS.vram), 'ok')
  assert.equal(thresholdState(null, HW_THRESHOLDS.temp), 'none')
  assert.equal(formatHw(null, '%'), '—'); assert.equal(formatHw(61.4, '°C'), '61 °C'); assert.equal(formatHw(148.2, 'W'), '148 W')
})
test('el intervalo crece si el muestreo es caro (coste ≤ 5 % del intervalo)', () => {
  assert.equal(refreshInterval(50), 10000)
  assert.equal(refreshInterval(800), 16000)
  assert.equal(refreshInterval(undefined), 10000)
})
