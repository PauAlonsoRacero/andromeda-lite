import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync, statSync } from 'node:fs'
import { basename, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { admit, effectiveVolume, playSound, configureSound, setManifest, resolveName, LEGACY, LEVELS, MIN_GAP_MS, MAX_PER_SECOND,
  silenceAll, _resetForTests, previewSound } from '../src/services/sound.js'
import { SOUND_MAP, NEVER, shouldSoundDone } from '../src/services/soundmap.js'

const MAN = JSON.parse(readFileSync(new URL('../public/sounds/manifest.json', import.meta.url)))
const meta = (id) => MAN.sounds.find((s) => s.id === id)
const st = () => ({ last: null, recent: [], ops: new Set(), voices: [] })
const ess = { level: 'essentials', volume: 0.5, background: false, incognito: false }
const full = { ...ess, level: 'complete' }

test('SND-03: volumen efectivo: silencio, límites e inválidos', () => {
  assert.equal(effectiveVolume(false, 1), 0)
  assert.equal(effectiveVolume(true, 2), 1)
  assert.equal(effectiveVolume(true, 'x'), 0)
})
test('SND-03: niveles: Apagado no reproduce nada; Esenciales no emite micro; Completo sí', () => {
  assert.deepEqual(LEVELS, ['off', 'essentials', 'complete'])
  for (const s of MAN.sounds) assert.equal(admit(s, { ...ess, level: 'off' }, st(), 0).ok, false, s.id)
  assert.equal(admit(meta('send'), ess, st(), 0).reason, 'level')
  assert.equal(admit(meta('send'), full, st(), 0).ok, true)
  assert.equal(admit(meta('task_done'), ess, st(), 0).ok, true)
})
test('SND-03: enfriamiento: 120 ms entre sonidos y como mucho 3 por segundo', () => {
  const s = st()
  s.last = 1000
  assert.equal(admit(meta('task_done'), ess, s, 1000 + MIN_GAP_MS - 1).reason, 'gap')
  s.recent = [100, 400, 700]; s.last = 700
  assert.equal(admit(meta('task_done'), ess, s, 900).reason, 'rate')
  assert.equal(MAX_PER_SECOND, 3)
})
test('SND-03: deduplicación por operación y prioridad sobre voces', () => {
  const s = st(); s.ops.add('op1')
  assert.equal(admit(meta('task_done'), ess, s, 0, { op: 'op1' }).reason, 'dedup')
  const v = st(); v.voices = [1, 2, 3].map((i) => ({ id: 'send' + i, rank: 1, until: 99999 }))
  const d = admit(meta('error'), full, v, 0)
  assert.equal(d.ok, true); assert.equal(d.evict.rank, 1)                  // T1 quita una T3
  assert.equal(admit(meta('send'), full, v, 0).reason, 'voices')           // T3 no quita a nadie
})
test('SND-03: foco e incógnito', () => {
  assert.equal(admit(meta('task_done'), ess, st(), 0, { focused: false }).reason, 'unfocused')
  assert.equal(admit(meta('task_done'), { ...ess, background: true }, st(), 0, { focused: false }).ok, true)
  assert.equal(admit(meta('send'), { ...full, background: true }, st(), 0, { focused: false }).reason, 'unfocused')
  assert.equal(admit(meta('send'), { ...full, incognito: true }, st(), 0).reason, 'incognito')
  assert.equal(admit(meta('incognito_off'), { ...full, incognito: true }, st(), 0).ok, true)
})

class FakeCtx {
  constructor() { this.state = 'running'; this.currentTime = 0; this.destination = {}; FakeCtx.started = []; FakeCtx.osc = 0 }
  createGain() { return { gain: { value: 1 }, connect() {} } }
  createOscillator() { FakeCtx.osc++; return {} }
  createBufferSource() { const s = { connect() {}, start(w) { FakeCtx.started.push(w) }, stop() { s.stopped = true } }; return s }
  resume() { return Promise.resolve() }
}
test('SND-03: motor con AudioContext simulado: silencio inmediato, autoplay y sin osciladores', async () => {
  globalThis.window = { AudioContext: FakeCtx, addEventListener() {}, removeEventListener() {} }
  Object.defineProperty(globalThis, 'navigator', { value: { userActivation: { hasBeenActive: true } }, configurable: true, writable: true })
  globalThis.fetch = async (u) => ({ json: async () => MAN, arrayBuffer: async () => new ArrayBuffer(8) })
  setManifest(MAN)
  configureSound({ level: 'complete', volume: 0.6 })
  const sound = await import('../src/services/sound.js')
  // buffers decodificados de mentira
  FakeCtx.prototype.decodeAudioData = (ab, ok) => ok({ duration: 0.2 })
  await sound.preloadSounds('/sounds/')
  _resetForTests()
  assert.equal(playSound('task_done', { focused: true }), true)
  assert.equal(FakeCtx.started.length, 1)
  assert.equal(FakeCtx.osc, 0, 'el motor v2 no usa osciladores')
  silenceAll()
  configureSound({ level: 'off' })
  assert.equal(playSound('task_done', { focused: true }), false)
  configureSound({ level: 'essentials' })
  _resetForTests()
  assert.equal(previewSound('send'), true)                                   // muestra de Ajustes aunque sea de «Completo»
  // sin gesto: no suena
  Object.defineProperty(globalThis, 'navigator', { value: { userActivation: { hasBeenActive: false } }, configurable: true, writable: true })
  _resetForTests()
  assert.equal(playSound('task_done', { focused: true }), false)
})

test('SND-04: compatibilidad de nombres antiguos y acciones «Nunca» mudas', () => {
  assert.equal(resolveName('done'), 'task_done')
  assert.equal(resolveName('newChat'), 'new_item')
  for (const n of ['minimize', 'maximize', 'switchTab', 'expand', 'collapse', 'panelClose', 'receive']) assert.equal(LEGACY[n], null, n)
})
test('SND-04: umbral de «terminado»: 8 s chat, 15 s agente; sin foco siempre', () => {
  assert.equal(shouldSoundDone('chat', 5000, true), false)
  assert.equal(shouldSoundDone('chat', 9000, true), true)
  assert.equal(shouldSoundDone('agent', 12000, true), false)
  assert.equal(shouldSoundDone('agent', 1000, false), true)
})

function walk(dir, out = []) {
  for (const f of readdirSync(dir)) { const p = join(dir, f); if (statSync(p).isDirectory()) walk(p, out); else if (/\.(jsx?|mjs)$/.test(f)) out.push(p) }
  return out
}
test('SND-04: tripwire: todo playSound del código es un evento del mapa, existe en el manifiesto y ninguno es «Nunca»', () => {
  const src = fileURLToPath(new URL('../src/', import.meta.url))
  const usados = new Set()
  for (const f of walk(src)) {
    if (basename(f) === 'sound.js') continue
    for (const m of readFileSync(f, 'utf8').matchAll(/(?<![\w.])(?:playSound|previewSound)\(\s*'([a-z_A-Z]+)'/g)) usados.add(m[1])
    for (const m of readFileSync(f, 'utf8').matchAll(/playSound\(\s*\w+\s*\?\s*'([a-z_]+)'\s*:\s*'([a-z_]+)'/g)) { usados.add(m[1]); usados.add(m[2]) }
  }
  for (const n of usados) {
    assert.ok(!NEVER.includes(n), `acción «Nunca» con sonido: ${n}`)
    assert.ok(n in SOUND_MAP, `evento fuera del mapa: ${n}`)
    assert.ok(meta(n), `evento sin archivo en el manifiesto: ${n}`)
  }
  for (const [id, lvl] of Object.entries(SOUND_MAP)) if (meta(id)) assert.equal(meta(id).level, lvl, `nivel de ${id} distinto del mapa`)
})
