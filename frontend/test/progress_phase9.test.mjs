// Fase 9.2 · las 8 enmiendas al contrato de Progreso (maestro 1.2 §9.2), cada una con su test.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { deriveProgress, ST, TERMINAL, HEARTBEAT_S, VISIBLE_CAP } from '../src/services/progress.js'

let SEQ = 0
const ev = (type, payload = {}, run = 'r1', ts = 1000 + SEQ) => ({ seq: ++SEQ, ts, run_id: run, type, payload })
const todo = (steps, run, ts) => ev('todo_update', { steps: steps.map(([text, status]) => ({ text, status })) }, run, ts)
const state = (s, run = 'r1', ts) => ev('state_change', { state: s }, run, ts)
const reset = () => { SEQ = 0 }
const plan = () => [['Leer', 'in_progress'], ['Escribir', 'pending'], ['Revisar', 'pending']]
const sum = (p) => Object.values(p.byStatus).reduce((a, b) => a + b, 0)

test('9.2.1 nada desaparece: un paso reemplazado queda como superseded, no oculto', () => {
  reset()
  const p = deriveProgress([state('started'), todo(plan()), todo([['Leer', 'done'], ['Revisar', 'in_progress']])], Infinity, { runActive: true })
  assert.equal(p.steps.length, 2)
  assert.ok(p.superseded.some(h => h.text === 'Escribir'), 'Escribir sigue visible como reemplazado')
})

test('9.2.2 identidad de total: total = suma de estados, en todos los puntos del registro', () => {
  reset()
  const evs = [state('started'), todo(plan()), todo([['Leer', 'done'], ['Escribir', 'in_progress'], ['Revisar', 'pending']]),
    ev('approval', { id: 'a1', name: 'write_file' }), ev('approval', { id: 'a1', decision: 'allow' }), state('done')]
  for (let i = 1; i <= evs.length; i++) {
    const p = deriveProgress(evs.slice(0, i), Infinity, { runActive: i < evs.length })
    assert.equal(p.counts.total, sum(p)); assert.equal(p.counts.total, p.stepCount)
  }
})

test('9.2.2 los contadores no se incrementan: repetir eventos no los cambia', () => {
  reset()
  const evs = [state('started'), todo(plan())]
  const a = deriveProgress(evs, Infinity, { runActive: true }), b = deriveProgress([...evs, ...evs, ...evs], Infinity, { runActive: true })
  assert.deepEqual(a.byStatus, b.byStatus)
})

test('9.2.3 completado solo sin pasos no terminales; con fallos → completado con incidencias', () => {
  reset()
  const ok = deriveProgress([state('started'), todo([['A', 'in_progress']]), todo([['A', 'done']]), state('done')])
  assert.equal(ok.finish, 'completed')
  reset()
  const bad = deriveProgress([state('started'), todo([['A', 'in_progress'], ['B', 'pending']]), todo([['A', 'failed'], ['B', 'done']]), state('done')])
  assert.equal(bad.finish, 'completed_with_issues')
  reset()
  const intr = deriveProgress([state('started'), todo([['A', 'in_progress']]), state('stopped')])
  assert.equal(intr.finish, 'interrupted'); assert.notEqual(intr.finish, 'completed')
  for (const f of [ok, bad, intr]) assert.ok(f.steps.every(s => TERMINAL.has(s.status)))
})

test('9.2.4 latido: sin eventos en N s el paso pasa a «sin respuesta», no gira ni se marca hecho', () => {
  reset()
  const evs = [state('started', 'r1', 1000), todo(plan(), 'r1', 1001)]
  const fresh = deriveProgress(evs, Infinity, { runActive: true, now: (1001 + 10) * 1000 })
  assert.equal(fresh.unresponsive, false); assert.equal(fresh.steps[0].status, ST.RUN)
  const stale = deriveProgress(evs, Infinity, { runActive: true, now: (1001 + HEARTBEAT_S + 1) * 1000 })
  assert.equal(stale.unresponsive, true); assert.equal(stale.steps[0].status, ST.NORESP)
  assert.equal(stale.byStatus.hecho, 0)
  const custom = deriveProgress(evs, Infinity, { runActive: true, now: (1001 + 31) * 1000, heartbeatS: 30 })
  assert.equal(custom.unresponsive, true)
  const sinReloj = deriveProgress(evs, Infinity, { runActive: true })             // sin `now` no hay veredicto (reducer puro)
  assert.equal(sinReloj.unresponsive, false)
})

test('9.2.5 cancelación en dos fases: cancelling → cancelled; lo en vuelo queda interrumpido, nunca hecho', () => {
  reset()
  const base = [state('started'), todo(plan())]
  const fase1 = deriveProgress([...base, state('cancelling')], Infinity, { runActive: true })
  assert.equal(fase1.cancelling, true); assert.equal(fase1.finish, 'cancelling')
  const fase2 = deriveProgress([...base, state('cancelling'), state('cancelled')], Infinity, { runActive: false })
  assert.equal(fase2.finish, 'cancelled')
  assert.equal(fase2.steps[0].status, ST.INT); assert.equal(fase2.steps[1].status, ST.CAN)
  assert.equal(fase2.byStatus.hecho, 0)
  // un `done` tardío tras pedir cancelar NO convierte lo cancelado en completado
  const tarde = deriveProgress([...base, state('cancelling'), state('done')], Infinity, { runActive: false })
  assert.equal(tarde.finish, 'cancelled'); assert.equal(tarde.byStatus.hecho, 0)
})

test('9.2.6 las esperas salen del registro: visibles tras cerrar y reabrir, y marcadas como caducadas', () => {
  reset()
  const evs = [state('started'), todo(plan()), ev('approval', { id: 'a1', name: 'run_command' })]
  const vivo = deriveProgress(evs, Infinity, { runActive: true })
  assert.equal(vivo.needsYou, true); assert.equal(vivo.steps[0].status, ST.WAIT); assert.equal(vivo.pendingApprovals[0].stale, false)
  const reabierto = deriveProgress(JSON.parse(JSON.stringify(evs)), Infinity, { runActive: false })     // otra sesión de la app
  assert.equal(reabierto.pendingApprovals.length, 1); assert.equal(reabierto.pendingApprovals[0].stale, true)
  assert.equal(reabierto.needsYou, false)
})

test('9.2.7 memoria acotada: lista visible con tope y compactación que no cambia plan ni contadores', () => {
  reset()
  const many = Array.from({ length: VISIBLE_CAP * 2 }, (_, i) => [`Paso ${i}`, i === VISIBLE_CAP + 5 ? 'in_progress' : i < VISIBLE_CAP + 5 ? 'done' : 'pending'])
  const evs = [state('started'), todo(many)]
  const p = deriveProgress(evs, Infinity, { runActive: true })
  assert.equal(p.steps.length, VISIBLE_CAP); assert.equal(p.counts.total, VISIBLE_CAP * 2); assert.equal(p.all.length, VISIBLE_CAP * 2)
  assert.ok(p.steps.some(s => s.id === p.liveId), 'el paso vivo sigue en la ventana')
  assert.equal(p.hiddenBefore + p.hiddenAfter + p.steps.length, p.all.length)
  const conCompactacion = deriveProgress([...evs, ev('context_compacted', { before: 9000, after: 2000 })], Infinity, { runActive: true })
  assert.deepEqual(conCompactacion.byStatus, p.byStatus); assert.deepEqual(conCompactacion.all.map(s => s.id), p.all.map(s => s.id))
})

test('9.2.8 privacidad: el módulo no tiene red ni telemetría', () => {
  const src = readFileSync(new URL('../src/services/progress.js', import.meta.url), 'utf8')
  assert.ok(!/\b(fetch|XMLHttpRequest|sendBeacon|WebSocket|EventSource|localStorage)\b/.test(src.replace(/\/\/.*$/gm, '')))
})
