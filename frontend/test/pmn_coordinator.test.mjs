import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { visibleGroups, countsMatch, flags, costLabel, actionRequest, isApprovalRequest, inboxOutcome, groupKey, blockKey, GROUP_ORDER } from '../src/services/coordinator.js'
import { LANG_IDS, localeBody } from './_i18n_text.mjs'

const board = { total: 3, counts: { waiting: 1, working: 1, done: 1, pending: 0 },
  groups: { waiting: [{ id: 'a' }], working: [{ id: 'b' }], done: [{ id: 'c' }], pending: [] } }

test('los grupos van en orden de atención y se omiten los vacíos', () => {
  assert.deepEqual(visibleGroups(board).map(g => g.group), ['waiting', 'working', 'done'])
  assert.deepEqual(visibleGroups(null), [])
})
test('el recuento del tablero coincide con las tarjetas', () => {
  assert.equal(countsMatch(board), true)
  assert.equal(countsMatch({ ...board, total: 5 }), false)
})
test('producido, verificado y aceptado son banderas separadas', () => {
  const f = flags({ produced: true, verified: false, accepted: false })
  assert.deepEqual(f.map(x => [x.id, x.on]), [['produced', true], ['verified', false], ['accepted', false]])
})
test('coste: medido o desconocido (null), nunca inventado', () => {
  assert.equal(costLabel({ known: false }), null)
  assert.equal(costLabel({ known: true, prompt_tokens: 10, completion_tokens: 5 }), '15 tok')
})
test('abrir una aprobación NAVEGA: no genera ninguna petición que apruebe', () => {
  const r = actionRequest('p', { type: 'open_approval', run_id: 'r1', approval_id: 'ap9', tool: 'send_email' })
  assert.deepEqual(r, { navigate: { run_id: 'r1', approval_id: 'ap9', tool: 'send_email' } })
  assert.equal(r.url, undefined)
  assert.equal(isApprovalRequest(actionRequest('p', { type: 'accept_result', task_id: 't1' })), false)
})
test('las acciones de la persona son peticiones explícitas; lo desconocido no hace nada', () => {
  assert.equal(actionRequest('p', { type: 'accept_proposal', task_id: 't 1' }).url, '/api/coordinator/tasks/t%201/accept-proposal')
  assert.equal(actionRequest('p', { type: 'rm_rf', task_id: 't' }), null)
  assert.equal(actionRequest('p', null), null)
})
test('resultado de la bandeja: duplicado, responder aquí, hilo, propuesta', () => {
  assert.equal(inboxOutcome({ duplicate: true, task_id: 'x' }).key, 'pmn.coord.duplicate')
  assert.equal(inboxOutcome({ kind: 'answer_here' }).key, 'pmn.coord.answer_here')
  assert.equal(inboxOutcome({ kind: 'continue_thread', task_id: 'x' }).key, 'pmn.coord.continued')
  assert.equal(inboxOutcome({ kind: 'propose_task', task_id: 'x' }).key, 'pmn.coord.proposed')
})
test('todas las claves pmn.coord.* usadas existen en los 6 idiomas', () => {
  const src = readFileSync(new URL('../src/components/CoordinatorBoard.jsx', import.meta.url), 'utf8') + readFileSync(new URL('../src/services/coordinator.js', import.meta.url), 'utf8')
  const keys = new Set([...src.matchAll(/'(pmn\.coord\.[a-z_]+)'/g)].map(m => m[1]))
  for (const g of GROUP_ORDER) keys.add(groupKey(g))
  for (const k of ['accept_proposal', 'accept_result', 'verify_result', 'integrate', 'approval', 'reconcile', 'data', 'deps', 'slot', 'resources']) keys.add(blockKey(k))
  assert.ok(keys.size >= 30)
  for (const id of LANG_IDS) {
    const body = localeBody(id)
    for (const k of keys) assert.ok(body.includes(`'${k}':`), `${id} sin ${k}`)
  }
})
