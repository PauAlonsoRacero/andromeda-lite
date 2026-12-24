import assert from 'node:assert/strict'
import test from 'node:test'
import { initClientLog, stopClientLog } from '../src/services/clientlog.js'

test('reiniciar diagnósticos desmonta observadores y restaura el cliente', async () => {
  const events = []
  const fetchMock = async (path, options) => {
    if (path === '/api/diagnostics/client') events.push(...JSON.parse(options.body).events)
    return { ok: true, json: async () => ({ available: true }) }
  }
  let observers = 0
  globalThis.window = Object.assign(new EventTarget(), { fetch: fetchMock })
  globalThis.document = Object.assign(new EventTarget(), { documentElement: {}, body: {} })
  globalThis.fetch = fetchMock
  globalThis.location = { href: 'http://localhost/' }
  globalThis.innerWidth = 1280
  globalThis.innerHeight = 720
  globalThis.devicePixelRatio = 1
  globalThis.matchMedia = () => ({ matches: false })
  globalThis.MutationObserver = class {
    observe() { observers++ }
    disconnect() { observers-- }
  }
  const originalWarn = console.warn
  try {
    await initClientLog()
    const firstFetch = window.fetch
    assert.notEqual(firstFetch, fetchMock)
    assert.equal(observers, 2)
    await initClientLog()
    assert.equal(window.fetch, firstFetch)
    stopClientLog()
    assert.equal(window.fetch, fetchMock)
    assert.equal(console.warn, originalWarn)
    assert.equal(observers, 0)
    await initClientLog()
    assert.notEqual(window.fetch, firstFetch)
    assert.equal(observers, 2)
  } finally {
    stopClientLog()
  }
  assert.equal(observers, 0)
  assert.equal(events.filter(event => event.event === 'pantalla · arranque').length, 2)
})
