import test from 'node:test'
import assert from 'node:assert/strict'
import { openExternal, safeHttp, searchUrl } from '../src/services/openurl.js'

test('safeHttp solo deja pasar http(s)', () => {
  assert.equal(safeHttp('https://a.com/x'), 'https://a.com/x')
  assert.equal(safeHttp('javascript:alert(1)'), null)
  assert.equal(safeHttp('file:///etc/passwd'), null)
  assert.equal(safeHttp('nada'), null)
})
test('searchUrl codifica la consulta', () => {
  assert.equal(searchUrl('audi tt mk3'), 'https://duckduckgo.com/?q=audi%20tt%20mk3')
  assert.equal(searchUrl('  '), null)
})
test('openExternal usa el backend (navegador predeterminado)', async () => {
  const calls = []
  const ok = await openExternal('https://a.com', { fetchImpl: async (u, o) => { calls.push([u, o.body]); return { ok: true, json: async () => ({ opened: true }) } }, openImpl: () => { throw new Error('no debe') } })
  assert.equal(ok, true); assert.equal(calls[0][0], '/api/system/open-url'); assert.match(calls[0][1], /a\.com/)
})
test('openExternal cae a window.open si el backend falla, y rechaza esquemas peligrosos', async () => {
  let opened = null
  assert.equal(await openExternal('https://b.com', { fetchImpl: async () => { throw new Error('x') }, openImpl: (u) => { opened = u } }), true)
  assert.equal(opened, 'https://b.com/')
  assert.equal(await openExternal('javascript:1', { fetchImpl: async () => ({ ok: true }) }), false)
})

// N41-002: el fallback solo cubre «backend no disponible»; una denegación/aprobación pendiente jamás abre una ventana
test('openExternal NO abre con window.open si el backend deniega (401/403/409)', async () => {
  for (const status of [401, 403, 409, 400]) {
    let opened = false
    const ok = await openExternal('https://c.com', { fetchImpl: async () => ({ ok: false, status, json: async () => ({}) }), openImpl: () => { opened = true; return {} } })
    assert.equal(ok, false, 'status ' + status); assert.equal(opened, false, 'status ' + status)
  }
})
test('openExternal sí cae a window.open si el backend no está disponible (5xx/404/red)', async () => {
  for (const status of [404, 500, 502, 503]) {
    let opened = null
    const ok = await openExternal('https://d.com', { fetchImpl: async () => ({ ok: false, status }), openImpl: (u) => { opened = u; return {} } })
    assert.equal(ok, true, 'status ' + status); assert.equal(opened, 'https://d.com/')
  }
})
test('openExternal: un popup nulo (bloqueado) no es éxito', async () => {
  assert.equal(await openExternal('https://e.com', { fetchImpl: async () => { throw new Error('x') }, openImpl: () => null }), false)
})
