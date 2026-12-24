import test from 'node:test'
import assert from 'node:assert/strict'
import { pickMime, speakable, chunkForSpeech, ttsAvailable, micAvailable, speak, rankVoices, chooseVoice, voiceInfo, ensureVoiceModel } from '../src/services/voice.js'

test('pickMime elige el primer formato soportado o vacío', () => {
  assert.equal(pickMime(m => m === 'audio/webm'), 'audio/webm')
  assert.equal(pickMime(() => false), '')
  assert.equal(pickMime(() => { throw new Error('x') }), '')
})
test('speakable quita código, imágenes y sintaxis', () => {
  const md = '# Título\n\nTexto **negrita** y `código`.\n\n```js\nconsole.log(1)\n```\n![gato](/api/images/file/a.png)\n- uno\n- [enlace](http://x.com)'
  const s = speakable(md)
  assert.equal(s, 'Título Texto negrita y código. uno enlace')
  assert.ok(!s.includes('console'))
})
test('chunkForSpeech respeta el máximo y no pierde texto', () => {
  const text = 'Primera frase corta. ' + 'Palabra '.repeat(60) + '. Última frase.'
  const parts = chunkForSpeech(text, 100)
  assert.ok(parts.every(p => p.length <= 100), JSON.stringify(parts.map(p => p.length)))
  assert.equal(parts.join(' ').replace(/\s+/g, ''), text.replace(/\s+/g, ''))
  assert.deepEqual(chunkForSpeech(''), [])
})
test('sin navegador no hay TTS ni micrófono y speak no lanza', () => {
  assert.equal(ttsAvailable(), false)
  assert.equal(micAvailable(), false)
  assert.equal(speak('hola'), false)
})

const V = (name, lang = 'es-ES', localService = true) => ({ name, lang, localService, voiceURI: name })
const VOCES = [V('Albert'), V('Mónica'), V('Paulina (Mejorada)', 'es-MX'), V('Zarvox'), V('Microsoft Elvira Online (Natural)', 'es-ES', false), V('Samantha', 'en-US'), V('Jorge (Premium)')]

test('voiceInfo: las de efecto valen 0, las Premium/Mejoradas/Natural son naturales y las remotas se marcan', () => {
  assert.equal(voiceInfo(V('Zarvox')).novelty, true)
  assert.equal(voiceInfo(V('Jorge (Premium)')).natural, true)
  assert.equal(voiceInfo(V('Paulina (Mejorada)')).natural, true)
  assert.equal(voiceInfo(V('Mónica')).natural, false)
  assert.equal(voiceInfo(V('Elvira Online (Natural)', 'es-ES', false)).online, true)
})

test('rankVoices: idioma pedido, sin voces de efecto, naturales primero y las locales antes que las de la nube', () => {
  const r = rankVoices(VOCES, 'es').map(x => x.voice.name)
  assert.deepEqual(r, ['Jorge (Premium)', 'Paulina (Mejorada)', 'Microsoft Elvira Online (Natural)', 'Mónica'])
  assert.ok(!r.includes('Samantha') && !r.includes('Albert') && !r.includes('Zarvox'))
})

test('rankVoices: si no hay del idioma usa las que haya; sin voces devuelve vacío', () => {
  assert.equal(rankVoices([V('Samantha', 'en-US')], 'ca')[0].voice.name, 'Samantha')
  assert.deepEqual(rankVoices([], 'es'), [])
})

test('chooseVoice: respeta la elegida y, si desapareció, cae a la más natural', () => {
  assert.equal(chooseVoice(VOCES, 'es', 'Mónica').name, 'Mónica')
  assert.equal(chooseVoice(VOCES, 'es', 'ya-no-existe').name, 'Jorge (Premium)')
  assert.equal(chooseVoice(VOCES, 'es', '').name, 'Jorge (Premium)')
  assert.equal(chooseVoice([], 'es', 'x'), null)
})

test('ensureVoiceModel: baja el modelo una vez y no insiste si ya está, se está bajando, falló o no hay motor', async () => {
  const llamadas = []
  const post = async (u, b) => { llamadas.push([u, b]) }
  const con = (info) => ensureVoiceModel(post, async () => info)
  assert.equal(await con({ package: true, installed: false, job: {} }), 'started')
  assert.deepEqual(llamadas, [['/api/voice/model/install', { model: 'base', consent: true }]])
  llamadas.length = 0
  assert.equal(await con({ package: true, installed: true }), 'installed')
  assert.equal(await con({ package: false, installed: false }), 'no_engine')
  assert.equal(await con({ package: true, installed: false, job: { status: 'downloading' } }), 'busy')
  assert.equal(await con({ package: true, installed: false, job: { status: 'error' } }), 'failed_before')
  assert.equal(llamadas.length, 0)
  assert.equal(await ensureVoiceModel(post, async () => { throw new Error('sin red') }), 'error')
})
