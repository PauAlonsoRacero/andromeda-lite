/** E11: el panel «Crear a partir de esto». */
import test from 'node:test'
import assert from 'node:assert/strict'
import { turnAt, clock, castVoices, panelNotes, panelError, phaseText, requestPanel, PIECES } from '../src/artifacts/studio/panel.js'

const tr = (k, v) => k + (v ? JSON.stringify(v) : '')
const sse = (evs) => new Response(evs.map((e) => `data: ${JSON.stringify(e)}\n\n`).join(''))

test('el texto sigue a lo que suena', () => {
  assert.deepEqual([0, 1.9, 2, 7, 99].map((s) => turnAt([0, 2, 5], s)), [0, 0, 1, 2, 2])
  assert.equal(turnAt([], 3), 0)
  assert.equal(clock(125.4), '2:05')
})
test('al leer el guion solo valen voces que no mandan el texto fuera', () => {
  const v = (name, online) => ({ voice: { name }, online })
  assert.equal(castVoices([v('Nube', true)]), undefined)
  const dos = castVoices([v('Nube', true), v('Mónica', false), v('Jorge', false)])
  assert.deepEqual([dos.A.voice.name, dos.B.voice.name, dos.B.pitch], ['Mónica', 'Jorge', 1])
  const una = castVoices([v('Montse', false)])
  assert.deepEqual([una.B.voice.name, una.B.pitch], ['Montse', 0.8])
})
test('se cuentan los pasos y se devuelve el final', async () => {
  const vistos = []
  const r = await requestPanel('a/b', { action: 'audio' }, { onEvent: (e) => vistos.push(e.type), fetchFn: async (u) => { assert.equal(u, '/api/studio/a%2Fb/panel'); return sse([{ type: 'phase', phase: 'voice', n: 0, total: 4 }, { type: 'done', notes: [] }]) } })
  assert.equal(r.type, 'done')
  assert.deepEqual(vistos, ['phase', 'done'])
  assert.equal(phaseText({ phase: 'voice', n: 0, total: 4 }, tr), 'st.pn_ph_voice{"n":1,"total":4}')
})
test('un corte o un rechazo son un error con su texto', async () => {
  assert.equal((await requestPanel('a', {}, { fetchFn: async () => sse([{ type: 'phase', phase: 'read' }]) })).code, 'model')
  const r = await requestPanel('a', {}, { fetchFn: async () => new Response('{"detail":"no_vision"}', { status: 409 }) })
  assert.equal(panelError(r, tr), 'st.pn_err_no_vision')
  assert.equal(panelError({ code: 'http', detail: 'x' }, tr), 'x')
})
test('los avisos y las piezas tienen su texto en los seis idiomas', async () => {
  assert.deepEqual(panelNotes([{ code: 'dropped', n: 2 }], tr), ['st.pn_note_dropped{"n":2}'])
  for (const l of ['es', 'en', 'ca', 'de', 'fr', 'zh']) {
    const d = Object.values(await import(`../src/i18n/art2/${l}.js`))[0]
    for (const k of [...PIECES.map(([k]) => k), 'note_no_voice', 'note_dropped', 'note_assumed', 'err_no_text', 'err_no_vision', 'err_voice', 'ph_read', 'ph_write', 'ph_look', 'ph_voice', 'to_auto', 'to_diagram', 'to_slide', 'to_app']) assert.ok(d[`st.pn_${k}`], `${l} ${k}`)
  }
})
