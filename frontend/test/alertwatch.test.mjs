import test from 'node:test'
import assert from 'node:assert/strict'
import { newWatch, readSample, onSample, onFailure, channel, COOLDOWN_MS, FAILURE_COOLDOWN_MS } from '../src/services/alertWatch.js'

const ON = { onError: true, onVramLow: true, onOllamaDown: true, browserNotif: false }
const ok = { ollama: { reachable: true }, sample: { alerts: [] } }
const down = { ollama: { reachable: false }, sample: { alerts: [] } }
const low = (code) => ({ ollama: { reachable: true }, sample: { alerts: [{ code }] } })
const run = (samples, prefs = ON, w = newWatch(), step = 30_000, t0 = 1e9) => samples.map((s, i) => onSample(w, readSample(s), prefs, t0 + i * step))

test('Ollama: avisa una vez al perderlo, no en cada lectura ni por un fallo suelto', () => {
  assert.deepEqual(run([ok, down, down, down, down]), [[], [], ['ollama'], [], []])
  assert.deepEqual(run([ok, down, ok, down, ok]).flat(), [])
})
test('Ollama: si nunca estuvo conectado no se «pierde» la conexión', () => {
  assert.deepEqual(run([down, down, down]).flat(), [])
})
test('un corte que va y viene no repite el aviso hasta pasado el enfriamiento', () => {
  const w = newWatch(), corte = [ok, down, down]
  assert.deepEqual(run(corte, ON, w).flat(), ['ollama'])
  assert.deepEqual(run(corte, ON, w, 30_000, 1e9 + 90_000).flat(), [])
  assert.deepEqual(run(corte, ON, w, 30_000, 1e9 + 90_000 + COOLDOWN_MS).flat(), ['ollama'])
})
test('memoria: VRAM llena o presión crítica en Apple Silicon; el resto de avisos del sistema no cuenta', () => {
  assert.deepEqual(run([ok, low('vram_high'), low('vram_high')]).flat(), ['memory'])
  assert.deepEqual(run([ok, low('memory_pressure_critical'), low('memory_pressure_critical')]).flat(), ['memory'])
  assert.deepEqual(run([ok, low('cpu_hot'), low('cpu_hot'), low('memory_pressure_warn'), low('memory_pressure_warn')]).flat(), [])
})
test('apagado no avisa, y encenderlo con el problema ya en marcha avisa una vez', () => {
  const w = newWatch(), off = { ...ON, onOllamaDown: false, onVramLow: false }
  assert.deepEqual(run([ok, down, down, low('vram_high'), low('vram_high'), down, down], off, w).flat(), [])
  assert.deepEqual(run([down, down], ON, w).flat(), ['ollama'])
})
test('sin datos no se inventa nada', () => {
  assert.deepEqual(run([ok, null, null, {}, {}]).flat(), [])
})
test('una respuesta fallida avisa solo si no la estás viendo, está encendido y no acaba de avisar', () => {
  const w = newWatch()
  assert.equal(onFailure(w, { seen: true }, ON, 1e9), false)
  assert.equal(onFailure(w, { seen: false }, { ...ON, onError: false }, 1e9), false)
  assert.equal(onFailure(w, { seen: false }, ON, 1e9), true)
  assert.equal(onFailure(w, { seen: false }, ON, 1e9 + 1000), false)
  assert.equal(onFailure(w, { seen: false }, ON, 1e9 + FAILURE_COOLDOWN_MS), true)
})
test('canal: notificación del sistema solo en segundo plano, con permiso y encendida; si no, dentro de la app', () => {
  assert.equal(channel({ hidden: true, prefs: { browserNotif: true }, permission: 'granted' }), 'system')
  assert.equal(channel({ hidden: false, prefs: { browserNotif: true }, permission: 'granted' }), 'app')
  assert.equal(channel({ hidden: true, prefs: { browserNotif: false }, permission: 'granted' }), 'app')
  assert.equal(channel({ hidden: true, prefs: { browserNotif: true }, permission: undefined }), 'app')   // WKWebView no tiene Notification
})
