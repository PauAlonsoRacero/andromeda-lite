import test from 'node:test'
import assert from 'node:assert/strict'
import { applyEvents, emptyRun, finishPlan } from '../src/services/agentRun.js'
import { preflightSuggest } from '../src/services/preflight.js'
import { openOutput, downloadOutput, openPlan } from '../src/services/outputActions.js'

// ── (1) progreso en vivo estilo Claude ───────────────────────────────────────────────────────────────────────────────────────
const PLAN = [1, 2, 3, 4, 5].map(i => ({ key: `intent.step.create_file.${i}`, text: 'p' + i, status: 'pending' }))

test('fase, intención con plan, «Pensando» en vivo y traza ordenada antes de que acabe la tarea', () => {
  let r = applyEvents(emptyRun(), [
    { type: 'phase', phase: 'understanding' },
    { type: 'intent', kind: 'create_file', plan: PLAN },
    { type: 'phase', phase: 'planning' },
    { type: 'phase', phase: 'thinking', round: 1 },
    { type: 'thinking_delta', text: 'Necesito ', round: 1 },
    { type: 'thinking_delta', text: 'un html', round: 1 },
  ], 6)
  assert.equal(r.phase, 'thinking')
  assert.equal(r.intent.kind, 'create_file')
  assert.equal(r.thinking, 'Necesito un html')
  assert.deepEqual(r.trace.map(x => [x.kind, x.open]), [['thinking', true]])
  assert.deepEqual(r.plan.map(p => p.status), ['done', 'in_progress', 'pending', 'pending', 'pending'])
  r = applyEvents(r, [
    { type: 'thinking_done', round: 1, ms: 900 },
    { type: 'assistant', text: 'Voy a crearlo.', calls: 1 },
    { type: 'phase', phase: 'tool', detail: 'write_file' },
    { type: 'tool_start', name: 'write_file', target: 'index.html' },
  ], 10)
  assert.equal(r.trace[0].open, false)
  assert.equal(r.trace[0].ms, 900)
  assert.deepEqual(r.trace.map(x => x.kind), ['thinking', 'narration', 'tool'])
  assert.equal(r.trace[2].state, 'active')                        // se ve mientras ocurre, no al terminar
  r = applyEvents(r, [{ type: 'tool', name: 'write_file', args: { path: 'index.html' }, ok: true, result: 'Creado' },
                      { type: 'phase', phase: 'writing' }, { type: 'assistant_delta', text: 'Listo' }], 13)
  assert.equal(r.trace[2].state, 'ok')
  assert.equal(r.trace[2].target, 'index.html')
  assert.equal(r.live, 'Listo')
  assert.deepEqual(r.plan.map(p => p.status), ['done', 'done', 'done', 'done', 'in_progress'])
  assert.ok(finishPlan(r).plan.every(p => p.status === 'done'))
})

test('un plan de update_plan manda sobre el de la intención y las fases ya no lo tocan', () => {
  let r = applyEvents(emptyRun(), [{ type: 'intent', kind: 'open', plan: PLAN.slice(0, 3) }], 1)
  r = applyEvents(r, [{ type: 'tool', name: 'update_plan', args: { items: ['a', 'b'] }, ok: true }, { type: 'phase', phase: 'writing' }], 3)
  assert.deepEqual(r.plan.map(p => p.text), ['a', 'b'])
  assert.deepEqual(r.plan.map(p => p.status), ['pending', 'pending'])
})

test('la traza tiene tope', () => {
  const evs = Array.from({ length: 100 }, (_, i) => ({ type: 'tool_start', name: 'read_file', target: 'f' + i }))
  assert.equal(applyEvents(emptyRun(), evs, 100).trace.length, 60)
})

// ── (5) la propuesta de plugin se decide ANTES de empezar ──────────────────────────────────────────────────────────────────
const SUG = { suggestion: { id: 'plugin:context7', kind: 'plugin', ref: 'context7', name: 'Context7' } }

test('preflight: con propuesta, la tarea espera a la decisión', async () => {
  let shown = null
  const p = preflightSuggest({ text: 'documentación de React', post: async () => SUG, show: (c) => { shown = c }, timer: () => {} })
  await new Promise(r => setTimeout(r, 5))
  assert.equal(shown.preflight, true)
  assert.equal(shown.s.ref, 'context7')
  shown.onDone('accept')
  assert.deepEqual(await p, { asked: true, choice: 'accept', id: 'plugin:context7' })
})

test('preflight: sin propuesta sigue enseguida; si se ignora, se sigue al vencer el tope; las skills no paran la tarea', async () => {
  assert.deepEqual(await preflightSuggest({ text: 'hola', post: async () => ({ suggestion: null }), show: () => assert.fail() }), { asked: true, choice: 'none' })
  assert.equal((await preflightSuggest({ text: 'x', post: async () => SUG, show: () => {}, timer: (f) => f() })).choice, 'timeout')
  assert.equal((await preflightSuggest({ text: 'x', post: async () => ({ suggestion: { kind: 'skill', ref: 'pdf' } }), show: () => assert.fail() })).asked, false)
  assert.equal((await preflightSuggest({ text: 'x', post: async () => { throw new Error('sin red') }, show: () => assert.fail() })).choice, 'error')
})

// ── (4) abrir/descargar sin que la ventana navegue al archivo ──────────────────────────────────────────────────────────────
test('escritorio: abrir y descargar nunca navegan la ventana', async () => {
  const calls = []
  const deps = { desktop: true, post: async (u, b) => { calls.push([u, b.app]); return { opened: true } },
                 openTab: () => assert.fail('no debe navegar'), download: async () => ({ ok: true, saved: '/Users/x/Downloads/a.html', name: 'a.html' }) }
  assert.deepEqual(await openOutput({ path: 'a.html' }, deps), { ok: true, key: 'out.revealed' })     // html: se enseña en su carpeta
  assert.deepEqual(await openOutput({ path: 'a.pdf' }, deps), { ok: true, key: 'out.opened' })
  assert.deepEqual(calls, [['/api/files/open-in', 'reveal'], ['/api/files/open-in', 'default']])
  assert.deepEqual(await downloadOutput({ path: 'a.html' }, deps), { ok: true, key: 'out.saved', detail: 'a.html' })
  assert.equal(openPlan({ path: 'x.md', project: 'p1' }, true).how, 'download')
})

test('escritorio: si el sistema no puede abrirlo, se muestra en su carpeta', async () => {
  const deps = { desktop: true, post: async (u, b) => (b.app === 'default' ? { error_key: 'x' } : { opened: true }), openTab: () => assert.fail(), download: async () => ({ ok: true }) }
  assert.equal((await openOutput({ path: 'a.png' }, deps)).key, 'out.revealed')
})

test('navegador: abrir en pestaña nueva', async () => {
  let url = ''
  await openOutput({ path: 'dir/a b.html' }, { desktop: false, openTab: (u) => { url = u }, post: () => assert.fail(), download: async () => ({ ok: true }) })
  assert.equal(url, '/api/files/raw?path=dir%2Fa%20b.html')
})
