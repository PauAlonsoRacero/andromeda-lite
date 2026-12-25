import test from 'node:test'
import assert from 'node:assert/strict'
import { summarizeTurn, projectNames } from '../src/services/activityHub.js'
import { build, normalizePath } from 'vite'
import solid from 'vite-plugin-solid'
import { JSDOM } from 'jsdom'
import { fileURLToPath } from 'node:url'

test('el resumen muestra un plan observado y prioriza las aprobaciones', () => {
  const turn = { state: 'thinking' }
  const run = { status: 'running', phase: 'tool', plan: [{ status: 'done' }, { status: 'in_progress', text: 'Leer' }] }
  assert.deepEqual(summarizeTurn(turn, run), { phase: 'tool', total: 2, completed: 1, step: run.plan[1], finished: false })
  assert.equal(summarizeTurn({ ...turn, privateChat: true }, run).step, null)
  run.approvals = [{ state: 'pending' }]
  assert.equal(summarizeTurn(turn, run).phase, 'approval')
  assert.equal(summarizeTurn({ state: 'failed' }, run).phase, 'failed')
  assert.equal(summarizeTurn(turn, { ...run, status: 'done' }).total, 0)
  assert.equal(projectNames({ getItem: () => 'no JSON' }).size, 0)
})

test('dos chats, un proyecto, progreso, volver al origen y cierre por Escape', async () => {
  const root = normalizePath(fileURLToPath(new URL('../', import.meta.url)))
  const fixture = root + 'test/turns-fixture.jsx'
  const result = await build({ root, configFile: false, publicDir: false, logLevel: 'error',
    plugins: [solid(), { name: 'turns-test', resolveId(id) { if (normalizePath(id) === fixture) return fixture },
      load(id) { if (id === fixture) return `
        import { render } from 'solid-js/web'
        import Hub from '../src/components/ActivityHub.jsx'
        import * as chat from '../src/stores/chat.js'
        import { setAgentRun } from '../src/stores/agent.js'
        window.fixture = { chat, setAgentRun }
        render(() => <Hub go={tab => window.destination = tab} incognito={() => false} />, document.body)
      ` } }],
    build: { write: false, minify: false, lib: { entry: fixture, formats: ['iife'], name: 'Fixture' } } })
  const dom = new JSDOM('<!doctype html><body></body>', { runScripts: 'outside-only', url: 'http://localhost/' })
  const w = dom.window
  try {
    w.fetch = async () => ({ ok: false, json: async () => ({}) })
    w.localStorage.setItem('andromeda_projects', JSON.stringify([{ id: 'proj', name: 'Aurora' }]))
    w.eval((Array.isArray(result) ? result[0] : result).output.find(o => o.type === 'chunk' && o.isEntry).code)
    const { chat, setAgentRun } = w.fixture
    const a = chat.newConversation('proj')
    chat.addUserMessage('Informe trimestral')
    chat.startAssistantMessage('a')
    chat.activateKind('code')
    assert.equal(chat.activeConvId(), null)
    assert.equal(chat.chatState.isStreaming, false)
    chat.showPlaceholder('En cola', null, 'a', 'queued')
    assert.equal(chat.streamContent(), '')
    const b = chat.newConversation(null, 'code')
    chat.addUserMessage('privado')
    chat.startAssistantMessage('b', true)
    chat.appendToken('Código', null, null, 'b')
    chat.activateKind('chat')
    assert.equal(chat.activeConvId(), a)
    assert.equal(chat.streamPlaceholder(), 'En cola')
    chat.activateKind('code')
    assert.equal(chat.activeConvId(), b)
    assert.equal(chat.streamContent(), 'Código')
    const find = sel => w.document.querySelector(sel)
    find('.turn-toggle').click()
    assert.equal(w.document.querySelectorAll('.turn-item').length, 2)
    assert.equal(find('.turn-item small').textContent, 'Aurora')
    assert.ok(!find('.turn-list').textContent.includes('privado'))
    assert.ok(!find('progress').hasAttribute('value'))
    chat.showPlaceholder('En cola', null, 'a', 'queued')
    assert.equal(find('.turn-item').dataset.phase, 'queued')
    assert.equal(find('.turn-symbol').dataset.phase, 'writing')
    chat.showPlaceholder('Pensando', null, 'a', 'thinking')
    setAgentRun({ status: 'running', phase: 'tool', plan: [{ status: 'done' }, { status: 'in_progress', text: 'Comprobar' }] }, a)
    assert.equal(find('progress').value, 1)
    assert.equal(find('progress').max, 2)
    assert.equal(find('.turn-step').textContent, 'Comprobar')
    setAgentRun({ status: 'waiting_approval' }, b)
    assert.equal(find('.turn-symbol').dataset.phase, 'approval')
    find('.turn-item').click()
    assert.equal(chat.activeConvId(), a)
    assert.equal(w.destination, 'chat')
    chat.appendToken('Informe', null, null, 'a')
    const expire = []
    const schedule = w.setTimeout.bind(w)
    w.setTimeout = (fn, delay, ...args) => delay === 8000 ? expire.push(fn) : schedule(fn, delay, ...args)
    chat.finalizeMessage('a', {})
    assert.equal(find('.turn-item').dataset.phase, 'done')
    find('.turn-toggle').click()
    w.document.dispatchEvent(new w.KeyboardEvent('keydown', { key: 'Escape' }))
    assert.equal(find('.turn-toggle').getAttribute('aria-expanded'), 'false')
    assert.equal(w.document.activeElement, find('.turn-toggle'))
    find('.turn-toggle').click()
    find('.turn-item:last-child').click()
    assert.equal(w.destination, 'code')
    assert.equal(chat.activeConvId(), b)
    chat.failMessage('b', 'error')
    assert.equal(find('.turn-hub'), null)
    assert.ok(chat.turns().some(r=>r.reqId==='b'))
    chat.startAssistantMessage('b2', true)
    expire.forEach(fn => fn())
    assert.equal(w.document.querySelectorAll('.turn-item').length, 1)
    assert.equal(chat.turns()[0].reqId, 'b2')
    chat.finalizeMessage('b2', {})
    expire.at(-1)()
    assert.equal(find('.turn-hub'),null)
    const x = chat.newConversation(null, 'code', 'one')
    const y = chat.newConversation(null, 'code', 'two')
    assert.notEqual(x, y)
    assert.equal(chat.newConversation(null, 'code', 'one'), x)
    assert.equal(chat.conversations().find(c => c.id === y).code.folderId, 'two')
    chat.setSection(a, '  Geografía  ')
    assert.equal(chat.conversations().find(c => c.id === a).section, 'Geografía')
  } finally { w.close() }
})
