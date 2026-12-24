import test from 'node:test'
import assert from 'node:assert/strict'
import axios from 'axios'

// MOD-01: almacén global de descargas. axios se sustituye por un falso servidor en memoria.
const servidor = { jobs: [], posts: 0 }
axios.get = async (url) => {
  if (url === '/api/models/pulls') return { data: { pulls: servidor.jobs, active: servidor.jobs.filter(j => !['done', 'error', 'cancelled'].includes(j.status)).length } }
  throw new Error('url ' + url)
}
axios.post = async (url, body) => {
  if (url === '/api/models/pull') {
    servidor.posts++
    let j = servidor.jobs.find(x => x.model === body.model_name && !['done', 'error', 'cancelled'].includes(x.status))
    if (!j) { j = { id: 'id' + servidor.posts, model: body.model_name, status: 'downloading', pct: 0, started: servidor.posts }; servidor.jobs.push(j) }
    return { data: { job: { ...j } } }
  }
  const m = url.match(/^\/api\/models\/pull\/(.+)\/cancel$/)
  if (m) { const j = servidor.jobs.find(x => x.id === m[1]); j.status = 'cancelled'; return { data: { cancelled: true } } }
  throw new Error('url ' + url)
}
const P = await import('../src/stores/pulls.js')

test('sin duplicados: dos peticiones del mismo modelo son una sola descarga', async () => {
  await P.startPull('qwen3:8b')
  await P.startPull('qwen3:8b')
  assert.equal(servidor.jobs.filter(j => j.model === 'qwen3:8b').length, 1)
  assert.ok(P.isActive('qwen3:8b'))
})

test('el estado vive fuera de los componentes y la espera se resuelve al terminar', async () => {
  const espera = P.waitPull('qwen3:8b')
  servidor.jobs.find(j => j.model === 'qwen3:8b').status = 'done'
  await P.refresh()
  assert.equal(await espera, 'done')
  assert.equal(P.pullOf('qwen3:8b').status, 'done')
})

test('cancelar marca la descarga como cancelada', async () => {
  await P.startPull('llama:70b')
  assert.equal(await P.cancelPull('llama:70b'), true)
  assert.equal(P.pullOf('llama:70b').status, 'cancelled')
})

test('reintentos limitados', async () => {
  for (let i = 0; i < P.MAX_RETRIES + 1; i++) {
    try { await P.startPull('roto:1') } catch (e) { assert.equal(e.key, 'err.pull_too_many_retries'); return }
    servidor.jobs.filter(j => j.model === 'roto:1').forEach(j => { j.status = 'error' })
    await P.refresh()
  }
  assert.fail('no limitó los reintentos')
})

test('texto de velocidad y tiempo restante', () => {
  assert.equal(P.speedText({ speed_bps: 10 * 2 ** 20, eta_s: 30 }), '10.0 MB/s · 30 s')
  assert.equal(P.speedText({ speed_bps: 2 ** 20, eta_s: 600 }), '1.0 MB/s · 10 min')
  assert.equal(P.speedText({ speed_bps: 0 }), '')
})
