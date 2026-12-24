import test from 'node:test'
import assert from 'node:assert/strict'
import { scopeOf, truncateAt, planLines, needsConfirmForce } from '../src/services/rewind.js'

const M = (role, id, cp) => ({ id, role, content: id, metadata: cp ? { agent_cp: cp } : null })
const MSGS = [M('user', 'u1'), M('assistant', 'a1', 5), M('user', 'u2'), M('assistant', 'a2', 9), M('user', 'u3'), M('assistant', 'a3', 12)]

test('scopeOf: código, conversación o ambos', () => {
  assert.deepEqual(scopeOf('code'), { code: true, chat: false })
  assert.deepEqual(scopeOf('chat'), { code: false, chat: true })
  assert.deepEqual(scopeOf('both'), { code: true, chat: true })
  assert.deepEqual(scopeOf('rara'), { code: false, chat: false })       // lo desconocido no hace nada
})
test('truncateAt: vuelve a justo antes del mensaje del usuario que originó el turno', () => {
  const r = truncateAt(MSGS, 9)
  assert.deepEqual(r.prefix.map(m => m.id), ['u1', 'a1'])
  assert.deepEqual(r.tail.map(m => m.id), ['u2', 'a2', 'u3', 'a3'])
  assert.equal(truncateAt(MSGS, 5).prefix.length, 0)
  assert.equal(truncateAt(MSGS, 99), null)
})
test('planLines resume qué se restaura y qué se borra', () => {
  const l = planLines({ files: [{ path: 'a', action: 'restore' }, { path: 'b', action: 'delete' }, { path: 'c', action: 'restore' }], conflicts: ['a'] })
  assert.deepEqual(l, { restore: ['a', 'c'], remove: ['b'], conflicts: ['a'] })
  assert.deepEqual(planLines(null), { restore: [], remove: [], conflicts: [] })
})
test('needsConfirmForce solo con 409 y conflictos', () => {
  assert.equal(needsConfirmForce({ status: 409, data: { conflicts: ['a'] } }), true)
  assert.equal(needsConfirmForce({ status: 200, data: {} }), false)
})

// ── cola de rehacer persistente ──
import { persistible, anchorOf, canRedo, queueBody, redoOffer } from '../src/services/rewind.js'

test('anchorOf: cuenta y último id de lo que queda (ignora mensajes a medias o vacíos)', () => {
  assert.deepEqual(anchorOf([M('user', 'u1'), M('assistant', 'a1')]), { count: 2, last_id: 'a1' })
  assert.deepEqual(anchorOf([]), { count: 0, last_id: null })
  assert.deepEqual(anchorOf([M('user', 'u1'), { id: 'a1', role: 'assistant', content: '', streaming: false }, { id: 'a2', role: 'assistant', content: 'x', streaming: true }]), { count: 1, last_id: 'u1' })
  assert.equal(persistible(null).length, 0)
})
test('canRedo: solo si la conversación sigue exactamente donde se dejó', () => {
  const prefix = [M('user', 'u1'), M('assistant', 'a1')]
  const a = anchorOf(prefix)
  assert.equal(canRedo(prefix, a), true)
  assert.equal(canRedo([...prefix, M('user', 'u9')], a), false)                    // se escribió otra cosa después
  assert.equal(canRedo([M('user', 'u1'), M('assistant', 'otro')], a), false)       // misma longitud, distinto último
  assert.equal(canRedo(prefix.slice(0, 1), a), false)
  assert.equal(canRedo([], anchorOf([])), true)                                    // volver al principio: la conversación está vacía
  assert.equal(canRedo([M('user', 'u1')], anchorOf([])), false)
  assert.equal(canRedo(prefix, null), false)
  assert.equal(canRedo(prefix, { count: 'dos' }), false)
})
test('queueBody: con conversación retirada lleva mensajes y ancla; solo código, no', () => {
  const tail = MSGS.slice(2)
  const b = queueBody({ cp: 9, preCp: 31, folderId: 'f1', tail, anchor: { count: 2, last_id: 'a1' }, incognito: false })
  assert.deepEqual(b, { cp: 9, pre_cp: 31, fid: 'f1', chat: true, messages: tail, anchor: { count: 2, last_id: 'a1' }, incognito: false })
  const c = queueBody({ cp: 9, preCp: 31, folderId: 'f1', tail: [], anchor: { count: 2, last_id: 'a1' }, incognito: true })
  assert.deepEqual(c, { cp: 9, pre_cp: 31, fid: 'f1', chat: false, messages: [], anchor: { count: 0, last_id: null }, incognito: true })
  assert.equal(queueBody({ cp: 1 }).pre_cp, null)
})
test('redoOffer: tras recargar solo se ofrece si es de esta carpeta y la conversación no siguió', () => {
  const prefix = MSGS.slice(0, 2)
  const q = { cp: 9, pre_cp: 31, fid: 'f1', chat: true, anchor: anchorOf(prefix), messages: MSGS.slice(2) }
  assert.deepEqual(redoOffer(q, 'f1', prefix), { pre_cp: 31, chat: true, cp: 9 })
  assert.equal(redoOffer(q, 'f2', prefix), null)                                   // otra carpeta
  assert.deepEqual(redoOffer(q, 'f1', [...prefix, M('user', 'nuevo')]), { pre_cp: 31, chat: false, cp: 9 })   // la conversación siguió: solo se rehace el código
  assert.equal(redoOffer({ ...q, pre_cp: null }, 'f1', [...prefix, M('user', 'nuevo')]), null)                 // y sin punto previo no hay nada que ofrecer
  assert.equal(redoOffer(null, 'f1', prefix), null)
  assert.deepEqual(redoOffer({ cp: 9, pre_cp: 31, fid: 'f1', chat: false, messages: [] }, 'f1', [...prefix, M('user', 'x')]), { pre_cp: 31, chat: false, cp: 9 })   // solo código: no depende de la conversación
  assert.equal(redoOffer({ cp: 9, pre_cp: null, chat: false, messages: [] }, 'f1', prefix), null)                                                                      // nada que rehacer
})
