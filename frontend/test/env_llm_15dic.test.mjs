import test from 'node:test'
import assert from 'node:assert/strict'
import { validarMensajePagina, pedirComplecion } from '../src/artifacts/page/pagemodel.js'
import { ENV_UTILS, utilsFor, runUtility } from '../src/artifacts/shared/envutils.js'

test('la página puede pedir una respuesta del LLM con forma acotada', () => {
  assert.deepEqual(validarMensajePagina({ andromeda: 'page', type: 'complete', id: 3, prompt: 'hola', max_tokens: 99999 }),
    { type: 'complete', id: 3, prompt: 'hola', max_tokens: 2048 })
  const m = validarMensajePagina({ andromeda: 'page', type: 'complete', id: 1, messages: [{ role: 'user', content: 'a', extra: 1 }] })
  assert.deepEqual(m.messages, [{ role: 'user', content: 'a' }])
  for (const bad of [
    { andromeda: 'page', type: 'complete', id: 0, prompt: 'x' }, { andromeda: 'page', type: 'complete', id: 1, prompt: '' },
    { andromeda: 'page', type: 'complete', id: 1, prompt: 'x'.repeat(20001) }, { andromeda: 'page', type: 'complete', id: 1, messages: [{ role: 'system', content: 'x' }] },
    { andromeda: 'page', type: 'complete', id: 1, messages: [] }, { andromeda: 'design', type: 'complete', id: 1, prompt: 'x' },
  ]) assert.equal(validarMensajePagina(bad), null)
})

test('la petición mediada va a la ruta del artefacto y devuelve el error del servidor', async () => {
  const calls = []
  const ok = await pedirComplecion('a1', { prompt: 'hola', max_tokens: 10 }, 'm', async (u, o) => { calls.push([u, JSON.parse(o.body)]); return { ok: true, json: async () => ({ text: 'hi' }) } })
  assert.equal(ok.text, 'hi'); assert.equal(calls[0][0], '/api/art2/a1/page/complete'); assert.deepEqual(calls[0][1], { max_tokens: 10, model: 'm', prompt: 'hola' })
  await assert.rejects(pedirComplecion('a1', { prompt: 'x' }, '', async () => ({ ok: false, status: 403, json: async () => ({ detail: 'no declara' }) })), /no declara/)
})

test('utilidades por entorno', async () => {
  assert.deepEqual(utilsFor('sheet'), ENV_UTILS.sheet); assert.deepEqual(utilsFor('nada'), [])
  const r = await runUtility('d1', 'summary', { selection: 'sel' }, async (u, o) => { assert.equal(u, '/api/art2/d1/assist'); assert.equal(JSON.parse(o.body).selection, 'sel'); return { ok: true, json: async () => ({ text: 'ok', model: 'x' }) } })
  assert.equal(r.text, 'ok')
})
