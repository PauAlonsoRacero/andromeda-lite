import { test } from 'node:test'
import assert from 'node:assert/strict'
import { agrupar, elegido, acciones, iconOf, reasonKey, screenUrl, actionUrl, subtitulo, KINDS } from '../src/services/environments.js'

const L = [
  { id: 'android:B', kind: 'android', label: 'B', available: true, state: 'stopped' },
  { id: 'android:A', kind: 'android', label: 'A', available: true, state: 'booted' },
  { id: 'local', kind: 'local', label: 'Este ordenador', available: true, state: 'booted' },
  { id: 'windows', kind: 'windows', label: 'Windows', available: false, reason: 'need_vm' },
  { id: 'x', kind: 'raro', label: 'Z', available: true },
]

test('agrupa en el orden fijo y pone primero lo encendido', () => {
  const g = agrupar(L)
  assert.deepEqual(g.map((x) => x.kind), ['local', 'android', 'windows', 'linux'])
  assert.deepEqual(g[1].items.map((e) => e.id), ['android:A', 'android:B'])
})

test('si el elegido desaparece vuelve a este ordenador', () => {
  assert.equal(elegido(L, 'ios:gone').id, 'local')
  assert.equal(elegido(L, 'android:B').id, 'android:B')
  assert.equal(elegido([], 'x'), null)
})

test('acciones según estado; nada para local ni para no disponibles', () => {
  assert.deepEqual(acciones(L[2]), { start: false, stop: false, screen: false })
  assert.deepEqual(acciones(L[3]), { start: false, stop: false, screen: false })
  assert.deepEqual(acciones({ ...L[1], can_screen: true }), { start: false, stop: true, screen: true })
  assert.deepEqual(acciones(L[0]), { start: true, stop: false, screen: false })
})

test('iconos, claves y urls', () => {
  assert.equal(iconOf('ios'), 'phone')
  assert.equal(iconOf('???'), 'monitor')
  assert.equal(reasonKey(''), 'env.reason.unavailable')
  assert.match(screenUrl('ios:1 2', 5), /ios%3A1%202\/screen\?t=5$/)
  assert.equal(actionUrl('docker:linux', 'start'), '/api/code/environments/docker%3Alinux/start')
  assert.equal(KINDS.length, 6)
})

test('subtítulo: motivo si no está disponible, detalle y estado si sí', () => {
  const t = (k) => k
  assert.equal(subtitulo(L[3], t), 'env.reason.need_vm')
  assert.equal(subtitulo({ ...L[1], detail: 'Emulador' }, t), 'Emulador · env.state.booted')
  assert.equal(subtitulo(L[2], t), '')
})
