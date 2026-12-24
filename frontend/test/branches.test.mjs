import test from 'node:test'
import assert from 'node:assert/strict'
import { startBranch, switchBranch, branchInfo } from '../src/services/branches.js'

const u = (id, c) => ({ id, role: 'user', content: c })
const a = (id, c) => ({ id, role: 'assistant', content: c })
const chat = () => [u('u1', 'hola'), a('a1', 'qué tal'), u('u2', 'cuánto es 2+2'), a('a2', '5')]

test('editar guarda la cola vieja y deja la nueva rama viva', () => {
  const m = chat()
  const r = startBranch(m, 2)
  assert.deepEqual(r.prefix.map(x => x.id), ['u1', 'a1'])
  assert.equal(r.branches.tails.length, 2)
  assert.equal(r.branches.cur, 1)
  assert.equal(r.branches.tails[1], null)
  assert.deepEqual(r.branches.tails[0].map(x => x.id), ['u2', 'a2'])
})

test('solo se edita un mensaje del usuario', () => {
  assert.equal(startBranch(chat(), 1), null)
  assert.equal(startBranch(chat(), 9), null)
})

test('ida y vuelta entre ramas conserva el contenido', () => {
  const m = chat()
  const r = startBranch(m, 2)
  // el chat tras reenviar: prefijo + mensaje nuevo (con ramas) + respuesta nueva
  const nuevo = [...r.prefix, { ...u('u3', 'cuánto es 2+2, seguro?'), branches: r.branches }, a('a3', '4')]
  const vieja = switchBranch(nuevo, 2, 0)
  assert.deepEqual(vieja.map(x => x.content), ['hola', 'qué tal', 'cuánto es 2+2', '5'])
  assert.deepEqual(branchInfo(vieja[2]), { cur: 0, total: 2 })
  const otra = switchBranch(vieja, 2, 1)
  assert.deepEqual(otra.map(x => x.content), ['hola', 'qué tal', 'cuánto es 2+2, seguro?', '4'])
  assert.deepEqual(branchInfo(otra[2]), { cur: 1, total: 2 })
})

test('la rama activa nunca se duplica dentro de tails', () => {
  const r = startBranch(chat(), 2)
  const nuevo = [...r.prefix, { ...u('u3', 'x'), branches: r.branches }, a('a3', 'y')]
  const vieja = switchBranch(nuevo, 2, 0)
  assert.equal(vieja[2].branches.tails[0], null)
  assert.ok(vieja[2].branches.tails[1])
})

test('editar otra vez desde una rama añade la tercera sin perder las anteriores', () => {
  let r = startBranch(chat(), 2)
  let m = [...r.prefix, { ...u('u3', 'v2'), branches: r.branches }, a('a3', 'r2')]
  r = startBranch(m, 2)
  m = [...r.prefix, { ...u('u4', 'v3'), branches: r.branches }, a('a4', 'r3')]
  assert.deepEqual(branchInfo(m[2]), { cur: 2, total: 3 })
  const v1 = switchBranch(m, 2, 0)
  assert.equal(v1[3].content, '5')
  const v2 = switchBranch(v1, 2, 1)
  assert.equal(v2[2].content, 'v2'); assert.equal(v2[3].content, 'r2')
})

test('índices inválidos o la rama actual no cambian nada', () => {
  const r = startBranch(chat(), 2)
  const m = [...r.prefix, { ...u('u3', 'x'), branches: r.branches }, a('a3', 'y')]
  for (const k of [-1, 5, 1, 0.5, 'a']) assert.equal(switchBranch(m, 2, k), m)
  assert.equal(switchBranch(m, 1, 0), m)          // sin ramas en ese índice
})

test('una cola vacía no rompe el cambio', () => {
  const r = startBranch(chat(), 2)
  const m = [...r.prefix, { ...u('u3', 'x'), branches: { tails: [null, null], cur: 1 } }, a('a3', 'y')]
  assert.equal(switchBranch(m, 2, 0), m)
})
