// ART2-007/008/026 (A4): bucle co-presente, vigilante de revisiones, resaltado, modelo de áreas con F6 y atajos por plataforma.
import test from 'node:test'
import assert from 'node:assert/strict'
import { createRevisionWatcher, createHighlights, emitRevision, REVISION_EVENT, conflictItems } from '../src/artifacts/shared/artcollab.js'
import { wantsExport, contextBlock, buildPrompt, createRunGuard, createCoChat } from '../src/artifacts/shared/cochat.js'
import { nextArea, createAreaFocus, createFocusReturn, registerEnvCommands, shortcutRows, envMilestones, escapeLevel, ENV_COMMANDS } from '../src/artifacts/shared/areas.js'
import { createDefaultRegistry } from '../src/services/commands.js'

const ART = { id: 'abc123abc123', type: 'docs', title: 'Informe', revision: 3 }

test('contexto estructurado: id, tipo, revisión y selección en JSON (no texto libre)', () => {
  const sel = { kind: 'block', block: 'bsel000001', base_revision: 3 }
  const m = contextBlock(ART, sel).match(/^<artifact_context>(.*)<\/artifact_context>$/)
  assert.deepEqual(JSON.parse(m[1]), { id: ART.id, type: 'docs', revision: 3, title: 'Informe', selection: sel })
  const p = buildPrompt('Sobre «{title}» ({id}, {type}): {ask}', ART, ' acorta ')
  assert.ok(p.startsWith('Sobre «Informe» (abc123abc123, docs): acorta') && p.includes('<artifact_context>'))
})

test('guardia entre pestañas (localStorage): la segunda pestaña no puede enviar mientras la primera trabaja', async () => {
  const mem = new Map()
  const storage = { getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v), removeItem: (k) => mem.delete(k) }
  let t = 1000
  const A = createRunGuard({ locks: null, storage, tabId: 'A', now: () => t }), B = createRunGuard({ locks: null, storage, tabId: 'B', now: () => t })
  const relA = await A.claim(ART.id)
  assert.equal(typeof relA, 'function')
  assert.equal(await B.claim(ART.id), null)
  relA()
  assert.equal(typeof (await B.claim(ART.id)), 'function')
  mem.clear()
  const r1 = await A.claim('x'); t += 60_000
  assert.equal(typeof (await B.claim('x')), 'function')         // un bloqueo caducado (pestaña muerta) no bloquea para siempre
  r1()
})

test('guardia con Web Locks: atómica, ifAvailable', async () => {
  const held = new Set()
  const locks = { request: (name, _o, cb) => { if (held.has(name)) return Promise.resolve(cb(null)); held.add(name); return Promise.resolve(cb({ name })).finally(() => held.delete(name)) } }
  const A = createRunGuard({ locks }), B = createRunGuard({ locks })
  const rel = await A.claim('z')
  assert.equal(await B.claim('z'), null)
  rel(); await new Promise((r) => setTimeout(r, 5))
  assert.equal(typeof (await B.claim('z')), 'function')
})

function fakeDeps(over = {}) {
  const a0 = ART, log = []
  const mem = new Map()
  const storage = { getItem: (k) => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v), removeItem: (k) => mem.delete(k) }
  const deps = {
    addUserMessage: (t) => log.push(['user', t]), startAssistantMessage: () => log.push(['start']), appendToken: (t) => log.push(['tok', t]),
    finalizeMessage: (_i, m) => log.push(['fin', m.agent_status]), failMessage: (_i, e) => log.push(['fail', e]),
    runAgent: async (o) => { log.push(['run', o.messages.at(-1).content, a0.id]); return { status: 'done', text: 'hecho', steps: [] } },
    cancelAgent: async () => { log.push(['cancel']); return true }, getModel: () => 'm1', history: () => [], convId: () => 'c1',
    guard: createRunGuard({ locks: null, storage, tabId: 'A' }), fetchFull: async () => ({ ...ART, revision: 5 }), onArt: (a, who) => log.push(['art', a.revision, who]),
    template: 'Sobre {title}: {ask}', ...over,
  }
  return { deps, log }
}

test('enviar desde la columna: mismo store, contexto estructurado y evento de revisión; no cambia de pantalla', async () => {
  const { deps, log } = fakeDeps()
  const cc = createCoChat(deps)
  const r = await cc.send(ART, 'acorta el párrafo', { selection: { kind: 'block', block: 'bsel000001', base_revision: 3 } })
  assert.deepEqual(r, { ok: true, status: 'done', revision: 5, cancelled: false, result: null })
  const run = log.find((l) => l[0] === 'run')
  assert.ok(run[1].includes('"selection"') && run[1].includes('<artifact_context>') && run[2] === ART.id)
  assert.deepEqual(log.find((l) => l[0] === 'art'), ['art', 5, 'agent'])
  assert.ok(!log.some((l) => l[0] === 'go-chat'))
})

test('sin envíos duplicados: doble pulsación en la misma pestaña y segunda pestaña', async () => {
  let release, runs = 0
  const { deps } = fakeDeps({ runAgent: () => new Promise((res) => { runs++; release = () => res({ status: 'done', text: '', steps: [] }) }) })
  const cc = createCoChat(deps)
  const first = cc.send(ART, 'uno')
  await new Promise((r) => setTimeout(r, 0))
  assert.deepEqual(await cc.send(ART, 'dos'), { ok: false, reason: 'busy' })
  const other = createCoChat({ ...deps, guard: createRunGuard({ locks: null, storage: deps.guard && { getItem: () => JSON.stringify({ tab: 'A', ts: Date.now(), n: 'x' }), setItem() {}, removeItem() {} }, tabId: 'B' }) })
  assert.deepEqual(await other.send(ART, 'tres'), { ok: false, reason: 'other_tab' })
  release(); await first
  assert.equal(runs, 1)
  assert.equal(cc.busy, false)
})

test('cancelar deja una revisión coherente y se informa cuál', async () => {
  let release
  const { deps, log } = fakeDeps({ runAgent: () => new Promise((res) => { release = () => res({ status: 'cancelled', text: '', steps: [] }) }) })
  const cc = createCoChat(deps)
  const p = cc.send(ART, 'cambia todo')
  await new Promise((r) => setTimeout(r, 0))
  await cc.cancel(); release()
  const r = await p
  assert.deepEqual(r, { ok: true, status: 'cancelled', revision: 5, cancelled: true, result: null })
  assert.ok(log.some((l) => l[0] === 'cancel') && log.some((l) => l[0] === 'art'))
})

test('sin modelo no se lanza nada; texto vacío se ignora', async () => {
  const { deps, log } = fakeDeps({ getModel: () => '' })
  const cc = createCoChat(deps)
  assert.deepEqual(await cc.send(ART, 'x'), { ok: false, reason: 'no_model' })
  assert.deepEqual(await cc.send(ART, '  '), { ok: false, reason: 'empty' })
  assert.ok(!log.some((l) => l[0] === 'run'))
})

test('vigilante de revisiones: trae el artefacto solo cuando la revisión sube y se para', async () => {
  const q = []
  const timers = { set: (fn) => { q.push(fn); return q.length }, clear: () => { q.length = 0 } }
  let rev = 3
  const got = []
  const w = createRevisionWatcher({ aid: ART.id, known: 3, timers, fetchRevision: async () => ({ revision: rev, actor: 'agent' }), fetchFull: async () => ({ ...ART, revision: rev }), onArt: (a, who) => got.push([a.revision, who]) })
  w.start()
  await q.shift()(); assert.deepEqual(got, [])
  rev = 4; await q.shift()(); assert.deepEqual(got, [[4, 'agent']])
  await q.shift()(); assert.equal(got.length, 1)
  w.stop(); assert.equal(q.length, 0); assert.equal(w.running, false)
})

test('vigilante: errores de red reintentan con espera creciente y no lanzan', async () => {
  const delays = []
  const timers = { set: (fn, ms) => { delays.push(ms); return 1 }, clear() {} }
  const w = createRevisionWatcher({ aid: 'x', known: 1, timers, intervalMs: 100, maxMs: 350, fetchRevision: async () => { throw new Error('net') }, fetchFull: async () => ({}), onArt() {} })
  w.start(); for (let i = 0; i < 4; i++) await w.poke()
  assert.deepEqual(delays, [100, 200, 350, 350, 350])
})

test('emitRevision dispara el evento con el artefacto; sin window no falla', () => {
  const ev = []
  const target = { dispatchEvent: (e) => ev.push(e) }
  assert.equal(emitRevision(ART, 'agent', target), true)
  assert.equal(ev[0].type, REVISION_EVENT); assert.equal(ev[0].detail.revision, 3)
  assert.equal(emitRevision(ART, 'agent', null), false)
})

test('resaltado temporal caduca', () => {
  const h = createHighlights(1000)
  h.mark(['B2', null, 'bxyz00001'], 0)
  assert.deepEqual([...h.active(500)].sort(), ['B2', 'bxyz00001'])
  assert.equal(h.has('B2', 999), true); assert.equal(h.has('B2', 1001), false)
  assert.equal(h.active(2000).size, 0)
  assert.equal(conflictItems([{ change: 'B2' }, { change: 'A1' }]), 'B2, A1')
})

test('áreas: F6 cicla las habilitadas con vuelta, Shift+F6 al revés', () => {
  assert.equal(nextArea('topbar', 1), 'chat'); assert.equal(nextArea('canvas', 1), 'dock'); assert.equal(nextArea('dock', 1), 'topbar'); assert.equal(nextArea('topbar', -1), 'dock')
  assert.equal(nextArea('topbar', 1, ['topbar', 'canvas']), 'canvas')                      // chat plegado
  assert.equal(nextArea('nada', 1), 'topbar'); assert.equal(nextArea('nada', -1), 'dock'); assert.equal(nextArea('x', 1, []), null)
})

test('foco restaurado: vuelve al último elemento del área y, si ya no existe, al primero', () => {
  const mk = (n) => ({ n, isConnected: true, focus() { focused.push(n) } })
  const focused = []
  const chatInput = mk('chat-input'), canvas = mk('canvas'), top = mk('top')
  const f = createAreaFocus({ getEl: (a) => ({ topbar: top, chat: mk('chat-first'), canvas }[a]) })
  f.remember('chat', chatInput)
  assert.equal(f.cycle('topbar', 1), 'chat'); assert.deepEqual(focused, ['chat-input'])
  chatInput.isConnected = false
  f.cycle('topbar', 1); assert.equal(focused.at(-1), 'chat-first')
  const fr = createFocusReturn(); const btn = mk('btn')
  fr.save(btn); assert.equal(fr.restore(mk('fb')), true); assert.equal(focused.at(-1), 'btn')
  fr.save({ isConnected: false, focus() {} }); fr.restore(top); assert.equal(focused.at(-1), 'top')
})

test('comandos del entorno por registro: F6 y Primary+/ → ⌘ en macOS y Ctrl en el resto', () => {
  for (const [pf, key] of [['mac', '⌘'], ['windows', 'Ctrl'], ['linux', 'Ctrl']]) {
    const reg = createDefaultRegistry({ platform: pf })
    registerEnvCommands(reg); registerEnvCommands(reg)                                     // idempotente
    const ran = []
    reg.bindHandlers({ 'env.area.next': () => ran.push('next'), 'env.area.prev': () => ran.push('prev'), 'env.shortcuts': () => ran.push('sc') })
    const ev = (o) => ({ key: '', target: { tagName: 'DIV' }, preventDefault() {}, defaultPrevented: false, ...o })
    reg.handleKey(ev({ key: 'F6' })); reg.handleKey(ev({ key: 'F6', shiftKey: true }))
    reg.handleKey(ev({ key: '/', ctrlKey: pf !== 'mac', metaKey: pf === 'mac' }))
    reg.handleKey(ev({ key: '/', ctrlKey: pf === 'mac', metaKey: pf !== 'mac' }))              // la otra tecla NO dispara
    assert.deepEqual(ran, ['next', 'prev', 'sc'], pf)
    assert.deepEqual(reg.conflicts(pf), [])
    const row = shortcutRows(reg, pf).find((r) => r.id === 'env.shortcuts')
    assert.equal(row.keys[0][0], key, pf)
  }
  assert.ok(ENV_COMMANDS.every((c) => !c.bindings.some((b) => /^Escape$/.test(b))))
})

test('anuncios por hitos: conflicto urgente, revisión del agente; nada por pulsación', () => {
  assert.deepEqual(envMilestones({ revision: 3 }, { revision: 4, actor: 'agent' }), [{ level: 'polite', key: 'art2.sr_revision', vars: { rev: 4 } }])
  assert.equal(envMilestones({ revision: 3 }, { revision: 4, actor: 'user' }).length, 0)
  assert.equal(envMilestones({}, { conflict: true })[0].level, 'assertive')
  assert.equal(envMilestones({ conflict: true }, { conflict: true }).length, 0)
})

test('Escape sale de un nivel de dentro afuera', () => {
  assert.equal(escapeLevel({ popover: true, expanded: true }), 'popover'); assert.equal(escapeLevel({ dialog: true, popover: true }), 'dialog')
  assert.equal(escapeLevel({ expanded: true }), 'expanded'); assert.equal(escapeLevel({}), null)
})

test('el mensaje actual se incluye una sola vez y cada artefacto conserva su historial', async () => {
  const calls = []
  function thread(id) {
    const history = []
    const { deps } = fakeDeps({
      convId: () => 'artifact:' + id, history: () => [...history],
      addUserMessage: content => history.push({ role: 'user', content }),
      runAgent: async job => { calls.push(job); return { status: 'done' } },
    })
    return createCoChat(deps)
  }
  const a = thread('a'), b = thread('b')
  await a.send({ ...ART, id: 'a' }, 'privado A')
  await b.send({ ...ART, id: 'b' }, 'privado B')
  await a.send({ ...ART, id: 'a' }, 'segunda')
  assert.deepEqual(calls.map(c => c.messages.length), [1, 1, 2])
  assert.equal(calls[2].messages[0].content, 'privado A')
  assert.doesNotMatch(JSON.stringify(calls[2]), /privado B/)
})

test('la edición en el lienzo no solicita archivos adicionales', () => {
  for (const q of ['Crea tres diapositivas', 'Dibuja un flujo sin exportar a PDF', 'Do not export to docx']) assert.equal(wantsExport(q), false)
  for (const q of ['Expórtalo en PDF', 'Export as JSON', 'Desa com a fitxer', 'Descarga la versión final']) assert.equal(wantsExport(q), true)
})
