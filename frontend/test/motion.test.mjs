import test from 'node:test'
import assert from 'node:assert/strict'
import { snapHz, hzFromIntervals, resolveFps, cleanFps, measureRefresh, DUR, UNMOUNT_AFTER } from '../src/services/motion.js'

test('snapHz redondea a frecuencias reales', () => {
  assert.equal(snapHz(59.7), 60); assert.equal(snapHz(118), 120); assert.equal(snapHz(143), 144); assert.equal(snapHz(NaN), 60)
})
test('hzFromIntervals: mediana robusta a un tirón', () => {
  const xs = Array(30).fill(8.33); xs[7] = 60
  assert.equal(hzFromIntervals(xs), 120)
  assert.equal(hzFromIntervals(Array(30).fill(16.7)), 60)
  assert.equal(hzFromIntervals([16]), 60)               // pocos datos: 60 por defecto
})
test('resolveFps: auto sigue a la pantalla; 120 en una de 60 Hz queda limitado', () => {
  assert.deepEqual(resolveFps('auto', 120), { target: 120, measured: 120, capped: false })
  assert.deepEqual(resolveFps('auto', 60), { target: 60, measured: 60, capped: false })
  assert.equal(resolveFps('120', 60).capped, true)
  assert.equal(resolveFps('60', 120).target, 60)
})
test('cleanFps y duraciones: el desmontaje llega DESPUÉS de que acabe la animación de cierre', () => {
  assert.equal(cleanFps('144'), 'auto'); assert.equal(cleanFps('120'), '120')
  assert.ok(UNMOUNT_AFTER > DUR.out)
})
test('measureRefresh con un reloj simulado a 120 Hz', async () => {
  let t = 0; const q = []
  const raf = (f) => { q.push(f); setImmediate(() => { t += 8.33; q.shift()?.(t) }) }
  assert.equal(await measureRefresh(300, raf, () => t), 120)
})

import { dockShift } from '../src/services/motion.js'
test('dockShift: acoplar viene de la derecha, soltar de la izquierda, sin cambio 0', () => {
  assert.equal(dockShift(false, true), 180)
  assert.equal(dockShift(true, false), -180)
  assert.equal(dockShift(true, true), 0)
  assert.equal(dockShift(false, false, 400), 0)
  assert.equal(dockShift(false, true, 400), 200)
})

import { frameStats } from '../src/services/motion.js'
test('las pausas de 100 ms cuentan en la cadencia y no se confunden con los Hz objetivo', () => {
  const values = [...Array(19).fill(10), 110]
  assert.deepEqual(frameStats(values), { frames: 20, fps: 66.7, p95_ms: 10, max_ms: 110, stalls_50ms: 1 })
  assert.equal(frameStats([0, NaN]), null)
})
