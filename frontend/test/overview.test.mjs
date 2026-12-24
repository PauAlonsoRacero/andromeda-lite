import test from 'node:test'
import assert from 'node:assert/strict'
import { pickVoices, planScript, playOverview } from '../src/services/overview.js'

const V = (name, lang, local = true) => ({ name, lang, localService: local })

test('pickVoices: dos voces distintas del idioma, locales primero', () => {
  const voces = [V('Zed', 'en-US'), V('Marta', 'es-ES', false), V('Jorge', 'es-ES'), V('Lucía', 'es-MX')]
  const r = pickVoices(voces, 'es')
  assert.equal(r.A.voice.name, 'Jorge')                  // la única local en español
  assert.notEqual(r.B.voice.name, r.A.voice.name)
  assert.ok(r.B.voice.lang.startsWith('es'))
  assert.equal(r.A.pitch, 1); assert.equal(r.B.pitch, 1)
})

test('pickVoices: una sola voz → B cambia de tono; sin voces → null; idioma ausente → cualquiera', () => {
  const uno = pickVoices([V('Solo', 'es-ES')], 'es')
  assert.equal(uno.A.voice.name, 'Solo'); assert.equal(uno.B.voice.name, 'Solo'); assert.ok(uno.B.pitch > 1)
  const nada = pickVoices([], 'es')
  assert.equal(nada.A.voice, null); assert.equal(nada.B.voice, null)
  assert.equal(pickVoices([V('X', 'en-US'), V('Y', 'en-GB')], 'fr').A.voice.name, 'X')
})

test('planScript: limpia Markdown, normaliza locutor y descarta vacíos', () => {
  const p = planScript([{ s: 'A', t: 'Hola **mundo**' }, { s: 'Z', t: 'raro' }, { s: 'B', t: '   ' }, null, { s: 'B', t: '`código` útil' }])
  assert.deepEqual(p, [{ s: 'A', t: 'Hola mundo' }, { s: 'A', t: 'raro' }, { s: 'B', t: 'código útil' }])
  assert.deepEqual(planScript(undefined), [])
})

function fakeSynth(voices = []) {
  const dichas = []
  const synth = {
    speaking: false, voices,
    getVoices() { return this.voices },
    speak(u) { dichas.push(u); this.cur = u },
    cancel() { const u = this.cur; this.cur = null; if (u) u.onerror?.({ error: 'canceled' }) },
    pause() { this.paused = true }, resume() { this.paused = false },
  }
  globalThis.speechSynthesis = synth
  globalThis.SpeechSynthesisUtterance = class { constructor(t) { this.text = t } }
  return { synth, dichas, termina: () => { const u = synth.cur; synth.cur = null; u?.onend?.() } }
}

test('playOverview: encadena los turnos, alterna voces y avisa al terminar', () => {
  const { dichas, termina } = fakeSynth([V('Jorge', 'es-ES'), V('Marta', 'es-ES')])
  const turnos = []; let fin = null
  const c = playOverview([{ s: 'A', t: 'uno' }, { s: 'B', t: 'dos' }], { lang: 'es', onTurn: (n, it, total) => turnos.push([n, it.s, total]), onEnd: (ok) => { fin = ok } })
  assert.equal(c.total, 2); assert.equal(dichas.length, 1); assert.equal(dichas[0].voice.name, 'Jorge')
  termina()
  assert.equal(dichas.length, 2); assert.equal(dichas[1].voice.name, 'Marta')
  termina()
  assert.deepEqual(turnos, [[0, 'A', 2], [1, 'B', 2]]); assert.equal(fin, true)
})

test('playOverview: saltar, pausar y parar; parar no vuelve a hablar', () => {
  const { dichas, synth, termina } = fakeSynth([V('Jorge', 'es-ES')])
  let fin = 'no'
  const c = playOverview([{ s: 'A', t: 'uno' }, { s: 'B', t: 'dos' }, { s: 'A', t: 'tres' }], { lang: 'es', onEnd: (ok) => { fin = ok } })
  c.jump(2); assert.equal(dichas.at(-1).text, 'tres'); assert.equal(c.current(), 2)
  c.jump(-5); assert.equal(dichas.at(-1).text, 'uno')       // se queda en los límites
  c.pause(); assert.equal(synth.paused, true); c.resume(); assert.equal(synth.paused, false)
  c.stop(); assert.equal(fin, false)
  const n = dichas.length; termina(); assert.equal(dichas.length, n)
})

test('playOverview: sin síntesis de voz o sin guion devuelve null', () => {
  delete globalThis.speechSynthesis; delete globalThis.SpeechSynthesisUtterance
  let fin = 'no'
  assert.equal(playOverview([{ s: 'A', t: 'x' }], { onEnd: (ok) => { fin = ok } }), null); assert.equal(fin, false)
  fakeSynth([])
  assert.equal(playOverview([], {}), null)
})
