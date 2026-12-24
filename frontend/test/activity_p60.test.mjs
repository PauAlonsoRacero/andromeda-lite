import { test } from 'node:test'
import assert from 'node:assert/strict'
import { emptyState, reduce, replay, strip, checklist, timeline, announce } from '../src/services/activity.js'

let SEQ = 0
const ev = (type, payload = {}, ts = 0) => ({ run_id: 'r', seq: ++SEQ, type, payload, timestamp: ts })
const inicio = () => { SEQ = 0; return [ev('run.started', { kind: 'agent' }, 100)] }

test('12/30 archivos: fracción solo con unidades verificadas', () => {
  const es = [...inicio(), ev('task.updated', { task_id: 't', status: 'in_progress', title: 'Leer archivos', done: 12, total: 30 })]
  const k = strip(replay(es))
  assert.deepEqual([k.kind, k.done, k.total], ['fraction', 12, 30])
})

test('generación sin total: indeterminado, nunca porcentaje', () => {
  const es = [...inicio(), ev('phase.changed', { phase: 'writing' }), ev('message.delta', { text: 'Hola' })]
  const k = strip(replay(es))
  assert.equal(k.kind, 'indeterminate')
  assert.equal(k.done, undefined)
})

test('aprobación pendiente es un estado distinto de trabajar', () => {
  const es = [...inicio(), ev('approval.required', { approval_id: 'a1', action: 'borrar notas.md' })]
  const s = replay(es)
  assert.deepEqual(strip(s), { kind: 'waiting', action: 'borrar notas.md' })
  assert.equal(timeline(s)[0].state, 'waiting')
  const s2 = reduce(s, ev('tool.started', { call_id: 'c', tool: 'delete' }))
  assert.equal(strip(s2).kind, 'indeterminate')
})

test('error y cancelación explícitos, con reintento', () => {
  const s = replay([...inicio(), ev('message.delta', { text: 'parcial' }), ev('run.failed', { code: 'timeout', message: 'tardó', retryable: true })])
  assert.deepEqual([strip(s).kind, strip(s).code, strip(s).retry, s.text], ['error', 'timeout', true, 'parcial'])
  const c = replay([...inicio(), ev('run.cancelled', { by: 'user', effects: ['escribió a.md'] })])
  assert.deepEqual(strip(c), { kind: 'cancelled', effects: ['escribió a.md'] })
})

test('ningún paso se completa porque el modelo lo diga', () => {
  const es = [...inicio(), ev('task.updated', { task_id: 't1', status: 'in_progress', title: 'Paso 1' }),
    ev('message.delta', { text: '✓ Paso 1 completado. Ya está hecho todo.' })]
  assert.equal(checklist(replay(es))[0].status, 'in_progress')
})

test('duplicados idempotentes y duración observada', () => {
  const es = [...inicio(), ev('tool.started', { call_id: 'c1', tool: 'read_file' }, 100), ev('tool.finished', { call_id: 'c1', tool: 'read_file', ok: true }, 100.25)]
  assert.deepEqual(replay([...es, ...es]), replay(es))
  assert.equal(timeline(replay(es))[0].ms, 250)
})

test('el anuncio no cambia con cada token', () => {
  const base = replay([...inicio(), ev('phase.changed', { phase: 'writing' })])
  const s1 = reduce(base, ev('message.delta', { text: 'a' }))
  const s2 = reduce(s1, ev('message.delta', { text: 'b' }))
  assert.equal(announce(s1), announce(s2))
  assert.equal(emptyState().status, 'pending')
})

test('los componentes no usan temporizadores para simular avance', async () => {
  const { readFileSync } = await import('node:fs')
  for (const f of ['ActivityStrip', 'TaskChecklist', 'ActivityTimeline'])
    assert.doesNotMatch(readFileSync(new URL(`../src/components/${f}.jsx`, import.meta.url), 'utf8'), /setInterval|setTimeout/)
  assert.doesNotMatch(readFileSync(new URL('../src/services/activity.js', import.meta.url), 'utf8'), /setInterval|setTimeout|Math\.random/)
})
