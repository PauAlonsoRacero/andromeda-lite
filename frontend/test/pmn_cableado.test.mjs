// PMN — cableado final de la interfaz. Eventos simulados; NO hay macOS/Windows/IME reales aquí.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { keyAction } from '../src/services/dock.js'
import { MEMORY_MODES, memoryModeField, setMemoryMode, memoryMode } from '../src/stores/memorymode.js'

const src = (f) => readFileSync(new URL(`../src/${f}`, import.meta.url), 'utf8')
const ev = (o) => ({ key: '', code: '', ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, ...o })

test('dock: Primary estricto por plataforma (⌘ en mac, Ctrl en Windows/Linux)', () => {
  assert.equal(keyAction(ev({ key: '`', metaKey: true }), 'mac'), 'toggle')
  assert.equal(keyAction(ev({ key: '`', ctrlKey: true }), 'mac'), null)
  assert.equal(keyAction(ev({ key: '`', ctrlKey: true }), 'windows'), 'toggle')
  assert.equal(keyAction(ev({ key: '`', metaKey: true }), 'windows'), null)
  assert.equal(keyAction(ev({ key: 'M', ctrlKey: true, shiftKey: true }), 'linux'), 'max')
  assert.equal(keyAction(ev({ key: '`', ctrlKey: true, altKey: true }), 'windows'), null)
})

test('dock: con el foco en un terminal no se intercepta Ctrl+`', () => {
  const term = { tagName: 'DIV', closest: (s) => (s.includes('.xterm') ? {} : null) }
  assert.equal(keyAction(ev({ key: '`', ctrlKey: true, target: term }), 'windows'), null)
})

test('memoria: modo por defecto no añade campos; un modo válido se envía; uno raro vuelve a normal', () => {
  setMemoryMode('normal')
  assert.deepEqual(memoryModeField(), {})
  setMemoryMode('read_only')
  assert.deepEqual(memoryModeField(), { memory_mode: 'read_only' })
  setMemoryMode('lo-que-sea')
  assert.equal(memoryMode(), 'normal')
  assert.deepEqual(MEMORY_MODES, ['normal', 'history_no_memory', 'read_only', 'temporary'])
})

test('el modo de memoria viaja en las dos rutas de chat y en el agente aunque cambie la sesión', async t => {
  const { openStream } = await import('../src/services/sse.js')
  const { runAgent } = await import('../src/stores/agent.js')
  const old = globalThis.window
  t.after(() => { if (old === undefined) delete globalThis.window; else globalThis.window = old })
  const bodies = []
  t.mock.method(globalThis, 'fetch', async (_, init) => {
    bodies.push(JSON.parse(init.body))
    return new Response('{}', { status: 400 })
  })
  setMemoryMode('read_only')
  const requestContext = { ...memoryModeField(), app_mode: 'chat' }
  setMemoryMode('normal')
  for (const desktop of [true, false]) {
    globalThis.window = { __ANDROMEDA_DESKTOP__: desktop }
    await new Promise(resolve => openStream({ prompt: 'hola', conversation_id: 'origen', requestContext, onError: resolve }))
  }
  await runAgent({ messages: [], model: 'modelo', convId: 'origen', requestContext })
  assert.equal(bodies.length, 3)
  for (const body of bodies) {
    assert.equal(body.memory_mode, 'read_only')
    assert.equal(body.app_mode, 'chat')
    assert.equal(body.conv_id || body.conversation_id, 'origen')
  }
})

test('CloseGuard: registra window.__andromedaClose, consulta el resumen y nunca resuelve aprobaciones', () => {
  const s = src('components/CloseGuard.jsx')
  assert.match(s, /window\.__andromedaClose = ask/)
  assert.match(s, /\/api\/runs\/active-summary/)
  assert.match(s, /\/api\/runs\/shutdown/)
  assert.doesNotMatch(s, /approve|decide|allow/i)
  assert.match(src('App.jsx'), /<CloseGuard \/>/)
})

test('paridad: las claves nuevas del cierre, coordinador y ámbito existen en los seis idiomas', () => {
  const need = ['close_body', 'coord_title', 'mm_title', 'scope_read_global', 'promote', 'promote_done']
  for (const l of ['es', 'en', 'ca', 'de', 'fr', 'zh']) {
    const t = src(`i18n/pmn/${l}.js`)
    for (const k of need) assert.match(t, new RegExp(`'pmn\\.${k}':`), `${l}:${k}`)
  }
  assert.ok(readdirSync(new URL('../src/i18n/pmn/', import.meta.url)).length >= 6)
})

test('los componentes nuevos están montados', () => {
  assert.match(src('components/ProjectsPanel.jsx'), /<CoordinatorBoard projectId=\{openId\(\)\}/)
  assert.match(src('components/ProjectContext.jsx'), /<ScopeToggle pid=\{p\.pid\} \/>/)
  assert.match(src('components/MemoryBlocks.jsx'), /<PromoteButton /)
  assert.match(src('components/MemoryExtras.jsx'), /<MemoryModeChip \/>/)
})
