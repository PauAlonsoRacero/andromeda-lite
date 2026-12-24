// SND-05: ajustes de sonido. Nivel segmentado, «también en segundo plano», volumen con muestra y una muestra por categoría;
// previewSound suena aunque el sonido sea de un nivel superior, pero nunca con el sonido apagado.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { configureSound, setManifest, previewSound, preloadSounds, _resetForTests, LEVELS } from '../src/services/sound.js'

const MAN = JSON.parse(readFileSync(new URL('../public/sounds/manifest.json', import.meta.url)))
const SRC = readFileSync(new URL('../src/components/SoundSettings.jsx', import.meta.url), 'utf8')

class FakeCtx {
  constructor() { this.state = 'running'; this.currentTime = 0; this.destination = {}; FakeCtx.started = [] }
  createGain() { return { gain: { value: 1 }, connect() {} } }
  createBufferSource() { const s = { connect() {}, start(w) { FakeCtx.started.push(w) }, stop() {} }; return s }
  decodeAudioData(ab, ok) { ok({ duration: 0.2 }) }
  resume() { return Promise.resolve() }
}

test('SND-05: una muestra por cada categoría del manifiesto, y cada muestra existe', () => {
  const m = SRC.match(/export const SAMPLES = (\[[\s\S]*?\]\])/)
  assert.ok(m, 'SAMPLES no encontrado')
  const samples = JSON.parse(m[1].replace(/'/g, '"'))
  const cats = [...new Set(MAN.sounds.map((s) => s.category))].sort()
  assert.deepEqual(samples.map(([c]) => c).sort(), cats)
  for (const [cat, id] of samples) assert.equal(MAN.sounds.find((s) => s.id === id)?.category, cat, id)
})

test('SND-05: nivel con control segmentado, segundo plano y volumen con muestra (desactivado si está apagado)', () => {
  assert.deepEqual(LEVELS, ['off', 'essentials', 'complete'])
  assert.match(SRC, /class="seg" role="group"/)
  assert.match(SRC, /aria-pressed=\{nivel\(\) === v\}/)
  assert.match(SRC, /soundBackground\(\)/)
  assert.match(SRC, /type="range"[^>]*disabled=\{nivel\(\) === 'off'\}/)
  assert.match(SRC, /onChange=\{\(\) => previewSound\('send'\)\}/)
})

test('SND-05: la muestra suena por encima del nivel elegido, pero nunca con el sonido apagado', async () => {
  globalThis.window = { AudioContext: FakeCtx, addEventListener() {}, removeEventListener() {} }
  Object.defineProperty(globalThis, 'navigator', { value: { userActivation: { hasBeenActive: true } }, configurable: true, writable: true })
  globalThis.fetch = async () => ({ json: async () => MAN, arrayBuffer: async () => new ArrayBuffer(8) })
  setManifest(MAN)
  configureSound({ level: 'essentials', volume: 0.5 })
  await preloadSounds('/sounds/')
  _resetForTests()
  assert.equal(previewSound('send'), true)                // «send» es de Completo; en Esenciales la muestra sí suena
  configureSound({ level: 'off' })
  _resetForTests()
  assert.equal(previewSound('send'), false)
  assert.equal(previewSound('task_done'), false)
})
