import test from 'node:test'
import assert from 'node:assert/strict'
import axios from 'axios'

// AME-032: sondeo secuencial, sin solapes, con plazo/señal en waitPull y sin revertir estados finales.
let vuelo = 0, maxVuelo = 0, gets = 0
let respuestas = []                     // cola de funciones () => Promise<{data}> | throw
axios.get = async () => {
  gets++; vuelo++; maxVuelo = Math.max(maxVuelo, vuelo)
  try { const f = respuestas.shift(); return await f() } finally { vuelo-- }
}
axios.post = async (url, body) => ({ data: { job: { id: 'p1', model: body.model_name, status: 'downloading', pct: 0, started: 1 } } })
const P = await import('../src/stores/pulls.js')
P.POLL.ms = 5; P.POLL.capMs = 20
const lento = (data, ms) => () => new Promise(r => setTimeout(() => r({ data }), ms))
const job = (status, pct = 0) => ({ id: 'p1', model: 'm:1', status, pct, started: 1 })

test('las peticiones nunca se solapan aunque sean más lentas que el intervalo', async () => {
  respuestas = [lento({ pulls: [job('downloading', 10)], active: 1 }, 30), lento({ pulls: [job('downloading', 20)], active: 1 }, 30), lento({ pulls: [job('done', 100)], active: 0 }, 30)]
  await P.startPull('m:1')
  assert.equal(await P.waitPull('m:1'), 'done')
  assert.equal(maxVuelo, 1)
})

test('una respuesta vieja no revierte un estado final', async () => {
  respuestas = [async () => ({ data: { pulls: [job('downloading', 50)], active: 0 } })]
  await P.refresh()
  assert.equal(P.pullOf('m:1').status, 'done')
})

test('fallos de red: backoff y recuperación; 404 es terminal y resuelve las esperas', async () => {
  P.pullOf('x')   // noop
  respuestas = []
  const n0 = gets
  await P.startPull('m:2').catch(() => {})
  respuestas = [async () => { throw new Error('red') }, async () => { throw new Error('red') }, async () => ({ data: { pulls: [{ id: 'p1', model: 'm:2', status: 'done', pct: 100, started: 2 }], active: 0 } })]
  assert.equal(await P.waitPull('m:2'), 'done')
  assert.ok(gets - n0 >= 3)
  // terminal
  respuestas = [async () => { const e = new Error('nf'); e.response = { status: 404 }; throw e }]
  const n1 = gets
  const w = P.waitPull('m:3', { timeoutMs: 500 }); P.startPull('m:3').catch(() => {})
  assert.equal(await w, 'error')
  await new Promise(r => setTimeout(r, 40))
  assert.equal(gets - n1, 1, 'no reintenta tras 404')
})

test('waitPull respeta plazo y señal y limpia sus esperas', async () => {
  respuestas = Array.from({ length: 50 }, () => async () => ({ data: { pulls: [{ id: 'q', model: 'z:1', status: 'downloading', started: 1 }], active: 1 } }))
  assert.equal(await P.waitPull('z:1', { timeoutMs: 30 }), 'timeout')
  const ac = new AbortController()
  const w = P.waitPull('z:1', { signal: ac.signal, timeoutMs: 0 }); ac.abort()
  assert.equal(await w, 'aborted')
  assert.equal(await P.waitPull('z:1', { signal: ac.signal }), 'aborted')
  respuestas = [async () => ({ data: { pulls: [{ id: 'q', model: 'z:1', status: 'cancelled', started: 1 }], active: 0 } })]
  await P.refresh()
})
