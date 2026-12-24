// UI-05 — vincular una conversación a un proyecto llega al backend (antes solo a localStorage y se perdía al volver a Proyectos).
import test from 'node:test'
import assert from 'node:assert/strict'

const mem = new Map()
globalThis.localStorage = { getItem: (k) => (mem.has(k) ? mem.get(k) : null), setItem: (k, v) => mem.set(k, String(v)), removeItem: (k) => mem.delete(k) }
const { setProjectLink } = await import('../src/services/projectsSync.js')
const KEY = 'andromeda_projects'
const local = () => JSON.parse(mem.get(KEY))
const seed = (p) => mem.set(KEY, JSON.stringify([p, { id: 'otro', name: 'O', conversationIds: ['z'], revision: 7 }]))

function fakeServer(responses) {
  const calls = []
  globalThis.fetch = async (url, init) => {
    calls.push({ url, method: init.method, body: JSON.parse(init.body) })
    const r = responses.shift()
    return { status: r.status, json: async () => r.data }
  }
  return calls
}

test('vincular: se ve ya en local y se envía solo conversationIds con la revisión vista', async () => {
  seed({ id: 'p1', name: 'P', conversationIds: ['a'], revision: 3 })
  const calls = fakeServer([{ status: 200, data: { revision: 4 } }])
  const done = setProjectLink('p1', 'b', true)
  assert.deepEqual(local()[0].conversationIds, ['b', 'a'])                         // síncrono: Proyectos lo lee al montarse
  await done
  assert.equal(calls.length, 1)
  assert.deepEqual(calls[0], { url: '/api/projects/p1', method: 'PUT', body: { changes: { conversationIds: ['b', 'a'] }, revision: 3 } })
  assert.equal(local()[0].revision, 4)
  assert.deepEqual(local()[1], { id: 'otro', name: 'O', conversationIds: ['z'], revision: 7 })   // los demás proyectos no se tocan
})

test('desvincular', async () => {
  seed({ id: 'p1', name: 'P', conversationIds: ['b', 'a'], revision: 4 })
  const calls = fakeServer([{ status: 200, data: { revision: 5 } }])
  await setProjectLink('p1', 'b', false)
  assert.deepEqual(calls[0].body.changes.conversationIds, ['a'])
  assert.deepEqual(local()[0].conversationIds, ['a'])
})

test('conflicto 409: adopta la versión del servidor y reaplica solo este vínculo', async () => {
  seed({ id: 'p1', name: 'P', conversationIds: ['a'], revision: 1 })
  const current = { id: 'p1', name: 'Otro nombre', conversationIds: ['x'], revision: 9 }
  const calls = fakeServer([{ status: 409, data: { current } }, { status: 200, data: { revision: 10 } }])
  await setProjectLink('p1', 'b', true)
  assert.equal(calls.length, 2)
  assert.deepEqual(calls[1].body, { changes: { conversationIds: ['b', 'x'] }, revision: 9 })
  assert.equal(local()[0].name, 'Otro nombre'); assert.equal(local()[0].revision, 10)
})

test('sin servidor o proyecto desconocido: no lanza y el vínculo queda en local', async () => {
  seed({ id: 'p1', name: 'P', conversationIds: [], revision: 1 })
  globalThis.fetch = async () => { throw new Error('sin red') }
  await setProjectLink('p1', 'b', true)
  assert.deepEqual(local()[0].conversationIds, ['b'])
  const calls = fakeServer([])
  await setProjectLink('no-existe', 'b', true)
  assert.equal(calls.length, 0)
})

test('dos vínculos seguidos se encadenan: el segundo usa la revisión que dejó el primero', async () => {
  seed({ id: 'p1', name: 'P', conversationIds: [], revision: 1 })
  const calls = fakeServer([{ status: 200, data: { revision: 2 } }, { status: 200, data: { revision: 3 } }])
  const a = setProjectLink('p1', 'a', true), b = setProjectLink('p1', 'b', true)
  await Promise.all([a, b])
  assert.deepEqual(calls.map(c => c.body.revision), [1, 2])
  assert.deepEqual(local()[0].conversationIds, ['b', 'a'])
})
