import test from 'node:test'
import assert from 'node:assert/strict'
import { esOrigenLocal, envolverFetch, interceptorAxios } from '../src/services/localorigin.js'

const O = 'http://127.0.0.1:8000'

test('esOrigenLocal: solo el origen exacto o rutas relativas de un solo "/"', () => {
  for (const u of ['/api/x', 'api/x', O + '/api/x', new URL(O + '/a'), new Request(O + '/a')]) assert.equal(esOrigenLocal(u, O), true, String(u))
  for (const u of ['//evil.com/api', 'http://127.0.0.1:8000.evil.com/x', 'http://127.0.0.1:8001/x', 'https://127.0.0.1:8000/x',
    'http://evil.com/x', 'http://127.0.0.1:8000@evil.com/x', '\\\\evil.com\\x', '/\\evil.com', 'javascript:alert(1)', '', null, undefined]) {
    assert.equal(esOrigenLocal(u, O), false, String(u))
  }
})

test('envolverFetch: el token solo viaja al origen local', async () => {
  const vistos = []
  const f = envolverFetch(async (input, init) => { vistos.push([input, new Headers(init && init.headers).get('X-Andromeda-Token')]); return {} }, 'T', O)
  await f('/api/a'); await f(O + '/api/b'); await f('//evil.com/api'); await f('http://127.0.0.1:8000.evil.com/x'); await f('http://127.0.0.1:9/x')
  await f(new Request(O + '/api/c')); await f(new Request('https://otro.com/x'))
  assert.deepEqual(vistos.map(v => v[1]), ['T', 'T', null, null, null, 'T', null])
})

test('envolverFetch respeta una cabecera ya puesta y no toca peticiones externas', async () => {
  let h
  const f = envolverFetch(async (_i, init) => { h = new Headers(init && init.headers).get('X-Andromeda-Token') }, 'T', O)
  await f('/api/a', { headers: { 'X-Andromeda-Token': 'otro' } })
  assert.equal(h, 'otro')
})

test('interceptor de axios: baseURL local sí; URL absoluta externa o con prefijo engañoso, no', () => {
  const add = interceptorAxios('T', O)
  const run = (cfg) => { const c = add({ headers: {}, ...cfg }); return c.headers['X-Andromeda-Token'] }
  assert.equal(run({ baseURL: '/api', url: '/x' }), 'T')
  assert.equal(run({ url: '/api/x' }), 'T')
  assert.equal(run({ url: O + '/api/x' }), 'T')
  assert.equal(run({ baseURL: '/api', url: 'https://evil.com/x' }), undefined)
  assert.equal(run({ url: '//evil.com/x' }), undefined)
  assert.equal(run({ baseURL: 'https://evil.com', url: '/x' }), undefined)
  assert.equal(run({ url: 'http://127.0.0.1:8000.evil.com/x' }), undefined)
})

test('interceptor de axios con AxiosHeaders (set)', () => {
  const add = interceptorAxios('T', O)
  const guardado = {}
  const cfg = add({ url: '/api/x', headers: { set: (k, v) => { guardado[k] = v } } })
  assert.equal(guardado['X-Andromeda-Token'], 'T'); assert.ok(cfg)
})
