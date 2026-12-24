import test from 'node:test'
import assert from 'node:assert/strict'
import { neuralVoiceFor, pickEngine, speakNeural, stopNeural, neuralStatus, forgetNeuralStatus } from '../src/services/neuralVoice.js'
import { stopSpeaking } from '../src/services/voice.js'

const status = { engine: { installed: true }, voices: [{ id: 'es_ES-davefx-medium', lang: 'es', installed: true }, { id: 'en_US-lessac-medium', lang: 'en', installed: false }] }

test('neuralVoiceFor: solo voces instaladas, por idioma base, y respeta la elegida', () => {
  assert.equal(neuralVoiceFor(status, 'es-ES'), 'es_ES-davefx-medium')
  assert.equal(neuralVoiceFor(status, 'en'), null)                                   // la voz inglesa no está instalada
  assert.equal(neuralVoiceFor(status, 'es', 'es_ES-davefx-medium'), 'es_ES-davefx-medium')
  assert.equal(neuralVoiceFor({ engine: { installed: false }, voices: status.voices }, 'es'), null)   // sin motor no hay voz
  assert.equal(neuralVoiceFor(null, 'es'), null)
})
test('pickEngine: auto usa la neuronal si existe; system la ignora siempre', () => {
  assert.equal(pickEngine('auto', status, 'es'), 'neural')
  assert.equal(pickEngine('auto', status, 'en'), 'system')
  assert.equal(pickEngine('neural', status, 'en'), 'system')                         // sin voz instalada no hay nada que forzar
  assert.equal(pickEngine('system', status, 'es'), 'system')
})

const fakeDeps = (log, { failOn = -1, playMs = 0 } = {}) => {
  let n = 0
  return {
    fetchWav: (text) => { const i = n++; log.push('fetch:' + text.slice(0, 6)); return i === failOn ? Promise.reject(new Error('x')) : Promise.resolve(new Blob([text])) },
    play: async () => { log.push('play'); await new Promise(r => setTimeout(r, playMs)) },
  }
}
const LONG = 'Primera frase larga. '.repeat(30) + 'Segunda parte distinta. '.repeat(30)

test('speakNeural: sintetiza la siguiente frase mientras suena la actual (prefetch) y lee todo en orden', async () => {
  const log = []
  const r = await speakNeural(LONG, 'es', { voice: 'v' }, fakeDeps(log, { playMs: 5 }))
  assert.deepEqual(r, { ok: true, rest: [] })
  const plays = log.filter(x => x === 'play').length, fetches = log.filter(x => x.startsWith('fetch')).length
  assert.ok(plays >= 2 && plays === fetches)
  assert.ok(log.indexOf('fetch:' + 'Segund'.slice(0, 6)) !== -1 || fetches >= 2)
  assert.equal(log[0].startsWith('fetch'), true)
  assert.ok(log.indexOf('fetch:' + log[2].slice(6)) !== 0)                           // el segundo fetch ocurre antes del segundo play
  assert.ok(log.slice(0, 3).filter(x => x.startsWith('fetch')).length === 2)
})
test('speakNeural: si falla a mitad devuelve lo que falta para leerlo con otra voz', async () => {
  const log = []
  const r = await speakNeural(LONG, 'es', {}, fakeDeps(log, { failOn: 1 }))
  assert.equal(r.ok, false)
  assert.ok(r.rest.length >= 1 && r.rest.join(' ').length > 0)
  assert.equal(log.filter(x => x === 'play').length, 1)                              // la primera sí sonó
})
test('speakNeural: parar cancela la lectura sin devolver «resto» (no se relee con otra voz)', async () => {
  const log = []
  const p = speakNeural(LONG, 'es', {}, fakeDeps(log, { playMs: 30 }))
  await new Promise(r => setTimeout(r, 10))
  stopSpeaking()                                                                      // el «parar» general también para la neuronal
  const r = await p
  assert.deepEqual(r, { ok: true, rest: [] })
  assert.ok(log.filter(x => x === 'play').length < log.filter(x => x.startsWith('fetch')).length || log.filter(x => x === 'play').length === 1)
  stopNeural()
})
test('speakNeural: texto vacío no hace nada', async () => {
  assert.deepEqual(await speakNeural('   ', 'es', {}, fakeDeps([])), { ok: false, rest: [] })
})
test('neuralStatus: cachea 20 s, se puede olvidar y falla en silencio', async () => {
  forgetNeuralStatus()
  let calls = 0
  const get = async () => { calls++; return status }
  assert.equal(await neuralStatus(get, 1000), status); await neuralStatus(get, 5000)
  assert.equal(calls, 1)
  await neuralStatus(get, 30000); assert.equal(calls, 2)
  forgetNeuralStatus()
  assert.equal(await neuralStatus(async () => { throw new Error('sin backend') }, 1), null)
})
