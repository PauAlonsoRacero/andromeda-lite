import test from 'node:test'
import assert from 'node:assert/strict'

// 16-dic: una tarea del agente en otro chat ya no cancela (ni pinta encima de) la que sigue generando en el anterior.
const J = (status, body) => ({ ok: status >= 200 && status < 300, status, json: async () => body })
let handler = null
globalThis.fetch = (url, init = {}) => new Promise((resolve, reject) => {
  const sig = init.signal
  const onAbort = () => reject(Object.assign(new Error('aborted'), { name: 'AbortError' }))
  if (sig?.aborted) return onAbort()
  sig?.addEventListener('abort', onAbort, { once: true })
  Promise.resolve(handler(String(url), init)).then(resolve, reject)
})
const A = await import('../src/stores/agent.js')
const { setActiveConvId } = await import('../src/stores/activeConv.js')
A.POLL.baseMs = 5; A.POLL.capMs = 20
const tick = (ms = 20) => new Promise(r => setTimeout(r, ms))

test('dos conversaciones con tareas a la vez: cada una conserva la suya y agentRun() es la de la abierta', async () => {
  let n = 0
  let liberarA
  handler = (url) => {
    if (url.endsWith('/api/agent/jobs')) return J(200, { job_id: 'job' + (++n) })
    if (url.includes('/job1')) return new Promise(r => { liberarA = () => r(J(200, { status: 'done', events: [{ type: 'assistant', text: 'RESP-A' }], next: 1, result: { text: 'RESP-A' } })) })
    if (url.includes('/cancel')) return J(200, {})
    return J(200, { status: 'done', events: [{ type: 'assistant', text: 'RESP-B' }], next: 1, result: { text: 'RESP-B' } })
  }
  setActiveConvId('A')
  const pA = A.runAgent({ messages: [], model: 'm', convId: 'A' })
  await tick(30)
  assert.equal(A.agentRun().status, 'running')
  setActiveConvId('B')                                             // el usuario se va a otra conversación y pide algo
  assert.equal(A.agentRun().status, 'idle')                        // la nueva no muestra el progreso de la otra
  assert.ok(A.isConvRunning('A'))
  const rB = await A.runAgent({ messages: [], model: 'm', convId: 'B' })
  assert.equal(rB.text, 'RESP-B')
  assert.ok(A.isConvRunning('A'))                                  // la de A sigue viva (antes quedaba «cancelada» en la interfaz)
  liberarA()
  const rA = await pA
  assert.equal(rA.status, 'done')
  assert.equal(rA.text, 'RESP-A')
  assert.equal(A.agentRun().text, 'RESP-B')
  setActiveConvId('A')
  assert.equal(A.agentRun().text, 'RESP-A')
  assert.deepEqual(A.runningConvs(), [])
})

test('«Detener» en una conversación no toca la tarea de otra', async () => {
  let n = 0
  handler = (url) => {
    if (url.endsWith('/api/agent/jobs')) return J(200, { job_id: 'k' + (++n) })
    if (url.includes('/cancel')) return J(200, {})
    return J(200, { status: 'running', events: [], next: 0 })
  }
  const pA = A.runAgent({ messages: [], model: 'm', convId: 'X' })
  const pB = A.runAgent({ messages: [], model: 'm', convId: 'Y' })
  await tick(30)
  await A.cancelAgent('X')
  assert.equal((await pA).status, 'cancelled')
  assert.ok(A.isConvRunning('Y'))
  await A.cancelAgent('Y')
  assert.equal((await pB).status, 'cancelled')
})
