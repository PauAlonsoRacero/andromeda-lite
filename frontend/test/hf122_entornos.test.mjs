import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { createQueue, baseFor, soloValores, parchar } from '../src/services/artifactfw.js'
import { createCoChat, pickModel } from '../src/artifacts/shared/cochat.js'
import { stepKey, canStep } from '../src/artifacts/shared/areas.js'
import { runUtility, diffWords } from '../src/artifacts/shared/envutils.js'

const leer = (f) => fs.readFileSync(new URL('../src/' + f, import.meta.url), 'utf8')

test('la cola envía en orden y un fallo no la atasca', async () => {
  const q = createQueue(), log = []
  const a = q.run(async () => { await new Promise((r) => setTimeout(r, 10)); log.push('a') })
  const b = q.run(async () => { log.push('b'); throw new Error('x') })
  const c = q.run(async () => { log.push('c') })
  await a; await assert.rejects(b); await c
  assert.deepEqual(log, ['a', 'b', 'c'])
})

test('un parche que esperó solo se adelanta si nada movió los índices', () => {
  assert.equal(baseFor(3, 5, new Map([[4, true], [5, true]])), 5)
  assert.equal(baseFor(3, 5, new Map([[4, true], [5, false]])), 3)      // se insertó o borró algo
  assert.equal(baseFor(3, 5, new Map([[4, true]])), 3)                  // la 5 es del asistente
  assert.ok(soloValores([{ op: 'set' }, { op: 'cell_set' }]) && !soloValores([{ op: 'set' }, { op: 'remove' }]))
})

test('parchar manda el actor solo si se indica', async () => {
  const old = globalThis.fetch, cuerpos = []
  globalThis.fetch = async (_u, o) => { cuerpos.push(JSON.parse(o.body)); return { ok: true, status: 200, json: async () => ({}) } }
  try { await parchar('x', 1, []); await parchar('x', 1, [], { actor: 'agent' }) } finally { globalThis.fetch = old }
  assert.ok(!('actor' in cuerpos[0]) && cuerpos[1].actor === 'agent')
})

test('modelo: el elegido, el primero si ya no está, y espera a que el motor arranque', async () => {
  const sleep = async () => {}
  assert.equal(await pickModel({ list: async () => ['a', 'b'], forced: () => 'b', sleep }), 'b')
  const avisos = []
  assert.equal(await pickModel({ list: async () => ['a'], forced: () => 'z', onFallback: (...x) => avisos.push(x), sleep }), 'a')
  assert.deepEqual(avisos, [['z', 'a']])
  let n = 0
  assert.equal(await pickModel({ list: async () => { if (++n < 3) throw new Error('503'); return ['c'] }, sleep }), 'c')
  assert.equal(await pickModel({ list: async () => [], sleep }), null)
  await assert.rejects(pickModel({ list: async () => { throw new Error('503') }, sleep }), /503/)
})

test('el estado ocupado se libera siempre', async () => {
  const visto = []
  const base = { guard: { claim: async () => () => {} }, setBusy: (v) => visto.push(v), addUserMessage() {}, startAssistantMessage() {}, failMessage() {}, history: () => [], convId: () => 'c', cancelAgent() {} }
  assert.equal((await createCoChat({ ...base, getModel: async () => null }).send({ id: 'x', revision: 1 }, 'hola')).reason, 'no_model')
  await assert.rejects(createCoChat({ ...base, getModel: async () => { throw new Error('503') } }).send({ id: 'x', revision: 1 }, 'hola'))
  assert.equal((await createCoChat({ ...base, guard: { claim: async () => null } }).send({ id: 'x', revision: 1 }, 'hola')).reason, 'other_tab')
  assert.deepEqual(visto, [true, false, true, false, true, false])
})

test('teclas de Deshacer y Rehacer fuera de los campos de texto', () => {
  const k = (key, x = {}) => stepKey({ key, metaKey: true, target: { tagName: 'DIV' }, ...x })
  assert.deepEqual([k('z'), k('Z', { shiftKey: true }), k('y'), k('z', { target: { tagName: 'INPUT' } }), k('z', { target: { isContentEditable: true } }), k('z', { metaKey: false })], ['undo', 'redo', 'redo', null, null, null])
  assert.ok(canStep({ revision: 4 }, 'undo') && !canStep({ revision: 1 }, 'undo') && !canStep({ revision: 4 }, 'redo'))
  assert.ok(!canStep({ revision: 4, hist: { back: [], fwd: [2] } }, 'undo') && canStep({ revision: 4, hist: { back: [], fwd: [2] } }, 'redo'))
})

test('la utilidad devuelve la propuesta aplicable y su base', async () => {
  let body
  const f = async (_u, o) => { body = JSON.parse(o.body); return { ok: true, json: async () => ({ text: 't', model: 'm', ops: [{ op: 'set' }], preview: [{ where: '1', before: 'a', after: 'b' }], base_revision: 7, skipped: 2, reason: undefined }) } }
  const r = await runUtility('x', 'titles', { target: { kind: 'slide_field' }, lang: 'ca' }, f)
  assert.equal(r.base, 7); assert.equal(r.skipped, 2); assert.equal(body.lang, 'ca'); assert.ok(body.target)
})

test('diferencia por palabras', () => {
  assert.deepEqual(diffWords('el gato negro', 'el perro negro'), [{ t: 'same', s: 'el ' }, { t: 'del', s: 'gato' }, { t: 'ins', s: 'perro' }, { t: 'same', s: ' negro' }])
  assert.deepEqual(diffWords('compra ya', 'Punto dos'), [{ t: 'del', s: 'compra ya' }, { t: 'ins', s: 'Punto dos' }])
  assert.deepEqual(diffWords('', 'x'), [{ t: 'ins', s: 'x' }])
})

test('regresiones: subida de imagen en JSON y aviso de deshacer con su import', () => {
  assert.match(leer('artifacts/slides/SlidesEnv.jsx'), /method: 'PUT', headers: \{ 'Content-Type': 'application\/json' \}/)
  assert.match(leer('artifacts/shared/CollabPanels.jsx'), /import \{ toast \}/)
  assert.ok(!leer('artifacts/shared/cochatRuntime.js').includes('/api/models/ollama'))
})

test('los seis idiomas tienen los textos nuevos', async () => {
  const es = (await import('../src/i18n/art2/es.js')).default
  const claves = Object.keys(es).filter((k) => /^art2\.(step|util_r_|util_(preview|apply_now|applied|skipped|left)|model_fallback)/.test(k))
  assert.ok(claves.length >= 14)
  for (const l of ['en', 'ca', 'de', 'fr', 'zh']) { const d = (await import(`../src/i18n/art2/${l}.js`)).default; for (const k of claves) assert.ok(d[k], `${l} ${k}`) }
})
