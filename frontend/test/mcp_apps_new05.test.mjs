// NEW-05: el puente solo acepta mensajes del iframe aislado y reenvía acciones al backend.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { checkMessage, handle } from '../src/services/mcpAppBridge.js'

const frame = {}
const ev = (data, o = {}) => ({ source: frame, origin: 'null', data, ...o })

test('mensajes falsificados o fuera de lista se rechazan', () => {
  assert.equal(checkMessage(ev({ jsonrpc: '2.0', id: 1, method: 'ui/initialize' }), frame).ok, true)
  assert.equal(checkMessage(ev({ jsonrpc: '2.0', id: 1, method: 'ui/initialize' }, { source: {} }), frame).why, 'source')
  assert.equal(checkMessage(ev({ jsonrpc: '2.0', id: 1, method: 'ui/initialize' }, { origin: 'http://127.0.0.1:8000' }), frame).why, 'origin')
  assert.equal(checkMessage(ev({ jsonrpc: '2.0', id: 1, method: 'secrets/get' }), frame).why, 'method')
  assert.equal(checkMessage(ev({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'x', arguments: [] } }), frame).why, 'params')
  assert.equal(checkMessage(ev({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'x', arguments: { a: 'y'.repeat(70000) } } }), frame).why, 'size')
  assert.equal(checkMessage(ev('texto'), frame).why, 'shape')
})

test('tools/call vuelve al backend con sesión, proyecto y servidor', async () => {
  const calls = []
  const post = async (url, body) => { calls.push([url, body]); return { text: 'ok' } }
  const r = await handle({ jsonrpc: '2.0', id: 7, method: 'tools/call', params: { name: 'panel', arguments: { q: 'a' } } },
    { id: 's1', project_id: 'p1', server_id: 'srv' }, post)
  assert.deepEqual(calls, [['/api/mcp/apps/s1/call', { project_id: 'p1', server_id: 'srv', tool: 'panel', arguments: { q: 'a' } }]])
  assert.equal(r.result.content[0].text, 'ok')
  const e = await handle({ jsonrpc: '2.0', id: 8, method: 'tools/call', params: { name: 'panel' } }, { id: 's1', server_id: 'srv' },
    async () => { throw { response: { data: { needs_approval: true } } } })
  assert.equal(e.error.message, 'needs_approval')
})

test('el iframe del panel va sin allow-same-origin y se cierra al desmontar', () => {
  const src = readFileSync(new URL('../src/components/McpRemote.jsx', import.meta.url), 'utf8')
  assert.match(src, /sandbox="allow-scripts"/)
  assert.doesNotMatch(src, /allow-same-origin/)
  assert.match(src, /onCleanup/)
  assert.match(src, /axios\.delete\(`\/api\/mcp\/apps\//)
})
