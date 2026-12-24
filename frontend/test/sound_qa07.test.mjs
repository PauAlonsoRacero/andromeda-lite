// QA-07 — simultaneidad: el motor encadena master → limitador → destino (sin él, 3 voces en fase recortan) y sigue
// funcionando si el entorno no ofrece DynamicsCompressor. Silencio inmediato y arranques sin audio.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { playSound, configureSound, setManifest, silenceAll, _resetForTests, preloadSounds, MAX_VOICES } from '../src/services/sound.js'

const MAN = JSON.parse(readFileSync(new URL('../public/sounds/manifest.json', import.meta.url)))

function mkCtx(withLimiter) {
  const calls = { connects: [], started: 0, stopped: 0 }
  const node = (name) => ({ name, connect(to) { calls.connects.push(`${name}->${to.name || 'destination'}`) } })
  class Ctx {
    constructor() { this.state = 'running'; this.currentTime = 0; this.destination = { name: 'destination' } }
    createGain() { const n = node('master'); n.gain = { value: 1 }; return n }
    createBufferSource() { const s = node('src'); s.start = () => { calls.started++ }; s.stop = () => { calls.stopped++ }; return s }
    decodeAudioData(ab, ok) { ok({ duration: 0.2 }) }
    resume() { return Promise.resolve() }
  }
  if (withLimiter) {
    Ctx.prototype.createDynamicsCompressor = function () {
      const n = node('limiter'); const p = () => ({ value: 0 })
      n.threshold = p(); n.knee = p(); n.ratio = p(); n.attack = p(); n.release = p(); return n
    }
  }
  return { Ctx, calls }
}

let _shared = null
async function arranque() {
  if (!_shared) {
    _shared = mkCtx(true)
    globalThis.window = { AudioContext: _shared.Ctx, addEventListener() {}, removeEventListener() {} }
    Object.defineProperty(globalThis, 'navigator', { value: { userActivation: { hasBeenActive: true } }, configurable: true, writable: true })
    globalThis.fetch = async () => ({ json: async () => MAN, arrayBuffer: async () => new ArrayBuffer(8) })
    setManifest(MAN)
    configureSound({ level: 'complete', volume: 1, background: false, incognito: false })
    await preloadSounds('/sounds/')
  }
  configureSound({ level: 'complete', volume: 1, background: false, incognito: false })
  _resetForTests()
  _shared.calls.started = 0; _shared.calls.stopped = 0
  return _shared.calls
}

test('el maestro pasa por un limitador antes del destino', async () => {
  const calls = await arranque()
  assert.equal(playSound('error', { focused: true }), true)
  assert.ok(calls.connects.includes('master->limiter') && calls.connects.includes('limiter->destination'), calls.connects.join())
  assert.ok(!calls.connects.includes('master->destination'))
})

test('sin DynamicsCompressor el audio sigue funcionando (master → destino)', async () => {
  const m = await import('../src/services/sound.js?sin-limitador')        // instancia nueva del módulo = contexto nuevo
  const { Ctx, calls } = mkCtx(false)
  const previo = globalThis.window
  globalThis.window = { AudioContext: Ctx, addEventListener() {}, removeEventListener() {} }
  m.setManifest(MAN); m.configureSound({ level: 'complete', volume: 1 })
  await m.preloadSounds('/sounds/'); m._resetForTests()
  assert.equal(m.playSound('error', { focused: true }), true)
  assert.ok(calls.connects.includes('master->destination'), calls.connects.join())
  globalThis.window = previo
})

test('simultaneidad: el motor admite como mucho MAX_VOICES a la vez y silenceAll detiene todas', async () => {
  const calls = await arranque()
  assert.equal(MAX_VOICES, 3)
  const t0 = performance.now()
  // lanza cuatro sonidos T1/T2 espaciados por encima de MIN_GAP_MS usando el reloj real: el motor decide solo
  const ids = ['error', 'plan_ready', 'approval_needed', 'success']
  let sonaron = 0
  for (const id of ids) {
    if (playSound(id, { focused: true })) sonaron++
    await new Promise((r) => setTimeout(r, 130))
  }
  assert.ok(sonaron >= 1 && calls.started === sonaron)
  assert.ok(sonaron - calls.stopped <= MAX_VOICES, `voces vivas ${sonaron - calls.stopped}`)
  silenceAll()
  assert.ok(calls.stopped >= Math.min(sonaron, MAX_VOICES) - 0, 'silenceAll detiene lo que suena')
  assert.ok(performance.now() - t0 < 5000)
})

test('configureSound off silencia al instante y no vuelve a sonar', async () => {
  const calls = await arranque()
  assert.equal(playSound('error', { focused: true }), true)
  configureSound({ level: 'off' })
  assert.ok(calls.stopped >= 1)
  assert.equal(playSound('error', { focused: true }), false)
})
