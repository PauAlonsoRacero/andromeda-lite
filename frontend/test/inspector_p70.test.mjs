import test from 'node:test'
import assert from 'node:assert/strict'
import { rows, sandboxRow } from '../src/services/inspector.js'

test('lo ausente o desconocido nunca se pinta como permitido', () => {
  const r = rows({ capabilities: { read: { estado: 'permitido', motivo: 'x' }, exec: { estado: 'raro' } } })
  assert.equal(r.find((x) => x.cls === 'read').state, 'permitido')
  assert.equal(r.find((x) => x.cls === 'exec').state, 'desconocido')
  assert.equal(r.find((x) => x.cls === 'network').state, 'desconocido')
  assert.equal(rows(null).every((x) => x.state === 'desconocido'), true)
  assert.equal(sandboxRow({}).state, 'desconocido')
  assert.equal(sandboxRow({ sandbox: { estado: 'bloqueado', kind: 'none', motivo: 'sandbox.pedido_no_disponible' } }).icon, '⛔')
})
