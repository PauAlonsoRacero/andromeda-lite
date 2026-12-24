import test from 'node:test'
import assert from 'node:assert/strict'

// AME-002/003/004: runAgent / cancelAgent / approveStep con un fetch falso (sin red, sin DOM).
const J = (status, body) => ({ ok: status >= 200 && status < 300, status, json: async () => body })
let handler = null
const calls = []
globalThis.fetch = (url, init = {}) => {
  calls.push({ url: String(url), method: init.method || 'GET' })
  return new Promise((resolve, reject) => {
    const sig = init.signal
    const onAbort = () => reject(Object.assign(new Error('aborted'), { name: 'AbortError' }))
    if (sig?.aborted) return onAbort()
    sig?.addEventListener('abort', onAbort, { once: true })
    Promise.resolve(handler(String(url), init)).then(resolve, reject)
  })
}
const A = await import('../src/stores/agent.js')
A.POLL.baseMs = 5; A.POLL.capMs = 20
const tick = (ms = 20) => new Promise(r => setTimeout(r, ms))
const reset = () => { calls.length = 0 }

test('AME-002: cancelar durante la espera entre sondeos termina runAgent (no se cuelga) aunque la cancelación remota falle', async () => {
  reset()
  handler = (url, init) => {
    if (url.endsWith('/api/agent/jobs')) return J(200, { job_id: 'j1' })
    if (url.includes('/cancel')) throw new Error('sin red')
    return J(200, { status: 'running', events: [], next: 0 })
  }
  const p = A.runAgent({ messages: [], model: 'm', convId: 'c' })
  await tick(40)
  const t0 = Date.now()
  await A.cancelAgent()
  const res = await Promise.race([p, tick(1000).then(() => 'COLGADO')])
  assert.notEqual(res, 'COLGADO')
  assert.equal(res.status, 'cancelled')
  assert.ok(Date.now() - t0 < 500)
  assert.equal(A.agentRun().status, 'cancelled')
})

test('AME-002: cancelar con un sondeo en vuelo aborta el fetch y la respuesta tardía se descarta', async () => {
  reset()
  let release
  handler = (url) => {
    if (url.endsWith('/api/agent/jobs')) return J(200, { job_id: 'j2' })
    if (url.includes('/cancel')) return J(200, { cancelled: true })
    return new Promise(r => { release = () => r(J(200, { status: 'running', events: [{ type: 'assistant', text: 'TARDE' }], next: 1 })) })
  }
  const p = A.runAgent({ messages: [], model: 'm', convId: 'c' })
  await tick(30)
  await A.cancelAgent()
  release?.()
  const res = await p
  assert.equal(res.status, 'cancelled')
  assert.notEqual(A.agentRun().text, 'TARDE')
})

test('AME-002: una ejecución nueva sustituye a la anterior sin pisar su estado', async () => {
  reset()
  let n = 0
  handler = (url) => {
    if (url.endsWith('/api/agent/jobs')) return J(200, { job_id: 'jn' + (++n) })
    if (url.includes('/jn1')) return J(200, { status: 'running', events: [{ type: 'assistant', text: 'VIEJO' }], next: 1 })
    return J(200, { status: 'done', events: [{ type: 'assistant', text: 'NUEVO' }], next: 1, result: { text: 'NUEVO' } })
  }
  const p1 = A.runAgent({ messages: [], model: 'm', convId: 'c' })
  await tick(30)
  const p2 = A.runAgent({ messages: [], model: 'm', convId: 'c' })
  const [r1, r2] = await Promise.all([p1, p2])
  assert.equal(r1.status, 'cancelled')
  assert.equal(r2.status, 'done')
  assert.equal(A.agentRun().text, 'NUEVO')
})

test('AME-004: 404 en el sondeo es terminal (error, sin reintentar)', async () => {
  reset()
  handler = (url) => url.endsWith('/api/agent/jobs') ? J(200, { job_id: 'j4' }) : J(404, { detail: 'trabajo no encontrado' })
  const res = await A.runAgent({ messages: [], model: 'm', convId: 'c' })
  assert.equal(res.status, 'error')
  assert.match(res.error, /no encontrado/)
  assert.equal(calls.filter(c => c.url.includes('/j4')).length, 1)
})

test('AME-004: un rechazo de fetch (red) se captura y se reintenta con backoff hasta recuperarse', async () => {
  reset()
  let k = 0
  handler = (url) => {
    if (url.endsWith('/api/agent/jobs')) return J(200, { job_id: 'j5' })
    if (++k <= 3) throw new TypeError('Failed to fetch')
    return J(200, { status: 'done', events: [], next: 0, result: { text: 'ok' } })
  }
  const res = await A.runAgent({ messages: [], model: 'm', convId: 'c' })
  assert.equal(res.status, 'done')
  assert.equal(k, 4)
})

test('AME-004: backoff acotado con jitter', () => {
  assert.equal(A.backoffMs(1, () => 0.5), 5)
  for (const f of [1, 3, 10, 50]) {
    const v = A.backoffMs(f, () => 1), w = A.backoffMs(f, () => 0)
    assert.ok(v <= A.POLL.capMs * 1.25 && w >= 0.75 * Math.min(A.POLL.capMs, A.POLL.baseMs))
  }
})

async function conAprobacion(approveHandler) {
  reset()
  let respondida = false
  handler = (url, init) => {
    if (url.endsWith('/api/agent/jobs')) return J(200, { job_id: 'ja' })
    if (url.includes('/approve')) return approveHandler(init)
    if (url.includes('/cancel')) return J(200, {})
    return J(200, respondida ? { status: 'done', events: [], next: 1, result: { text: 'fin' } }
      : { status: 'waiting_approval', events: [{ type: 'approval', id: 'ap1', name: 'write_file', args: {} }], next: 1 })
  }
  handler.responder = () => { respondida = true }
  const p = A.runAgent({ messages: [], model: 'm', convId: 'c' })
  for (let i = 0; i < 50 && !A.agentRun().approvals.length; i++) await tick(10)
  return { p, responder: () => { respondida = true } }
}

test('AME-003: fallo de red o 500 NO cierra la tarjeta (estado error, reintentable); sin dobles clics', async () => {
  let n = 0
  const { p, responder } = await conAprobacion(() => { n++; throw new TypeError('Failed to fetch') })
  const [a, b] = await Promise.all([A.approveStep('ap1', 'once'), A.approveStep('ap1', 'once')])
  assert.equal(n, 1, 'un solo POST')
  assert.equal([a, b].filter(r => r.state === 'sending').length, 1)
  const c = A.agentRun().approvals.find(x => x.id === 'ap1')
  assert.equal(c.state, 'error')
  await A.cancelAgent(); await p
})

test('AME-003: 409 marca caducada con el motivo y refresca; 200 cierra la tarjeta', async () => {
  let modo = 409
  const { p, responder } = await conAprobacion(() => modo === 409 ? J(409, { detail: 'la aprobación caducó' }) : J(200, { success: true, state: 'approved' }))
  const r1 = await A.approveStep('ap1', 'deny')
  assert.equal(r1.state, 'expired')
  assert.match(A.agentRun().approvals[0]?.error || '', /caducó/)
  modo = 200
  A.agentRun().approvals[0].state = 'pending'   // simula que el sondeo repone la tarjeta
  const r2 = await A.approveStep('ap1', 'once')
  assert.equal(r2.ok, true)
  assert.equal(A.agentRun().approvals.length, 0)
  responder()
  assert.equal((await p).status, 'done')
})

test('22-dic: una tarea que quedó huérfana al recargar se vuelve a seguir sin crear otra', async () => {
  reset()
  const jobs = [{ id: 'jx', conv: 'otra', status: 'running', created: 5 }, { id: 'jh', conv: 'ch', status: 'waiting_approval', created: 4 }]
  handler = (url) => {
    if (url.endsWith('/api/agent/jobs')) return J(200, { jobs })
    return J(200, { status: 'done', events: [], next: 0, result: { text: 'Listo' } })
  }
  assert.equal((await A.orphanJob('ch')).id, 'jh')
  assert.equal(await A.orphanJob('nadie'), null)
  calls.length = 0
  const res = await A.runAgent({ attach: 'jh', convId: 'ch' })
  assert.equal(res.text, 'Listo')
  assert.equal(calls.filter(c => c.method === 'POST').length, 0)
  jobs[1].status = 'done'
  assert.equal(await A.orphanJob('ch'), null)                                  // ya respondida: no se repite
  assert.equal((await A.orphanJob('ch', 3000)).id, 'jh')                       // terminó mientras la ventana no miraba
})
