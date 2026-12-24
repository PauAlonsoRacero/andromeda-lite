import test from 'node:test'
import assert from 'node:assert/strict'
import { validarMensaje, frameUrl, FRAME_SANDBOX, opEditarElemento, opNodo, miniatura, TYPES } from '../src/services/artifactfw.js'

test('el iframe de diseño no recibe same-origin', () => {
  assert.equal(FRAME_SANDBOX, 'allow-scripts')
  assert.ok(!FRAME_SANDBOX.includes('same-origin'))
})

test('validarMensaje: solo acepta la forma conocida y acotada', () => {
  assert.deepEqual(validarMensaje({ andromeda: 'design', type: 'ready' }), { type: 'ready' })
  const ok = validarMensaje({ andromeda: 'design', type: 'select', path: [0, 2], tag: 'H2', text: 'Hola' })
  assert.deepEqual(ok, { type: 'select', path: [0, 2], tag: 'h2', text: 'Hola' })
  for (const mal of [null, 'x', [], {}, { type: 'select', path: [0] }, { andromeda: 'design', type: 'eval', code: 'x' },
    { andromeda: 'design', type: 'select', path: ['a'] }, { andromeda: 'design', type: 'select', path: [-1] },
    { andromeda: 'design', type: 'select', path: new Array(25).fill(0) }, { andromeda: 'design', type: 'select', path: 'x' }]) {
    assert.equal(validarMensaje(mal), null)
  }
  assert.equal(validarMensaje({ andromeda: 'design', type: 'select', path: [], text: 'x'.repeat(999) }).text.length, 200)
})

test('frameUrl codifica id, lienzo y revisión', () => {
  assert.equal(frameUrl('abc123', 'a 1/../x', 4), '/api/art/abc123/frame/a%201%2F..%2Fx?r=4')
})

test('parches de edición', () => {
  assert.deepEqual(opEditarElemento('a1', [0, 1], { text: 'Hola' }), { op: 'edit_element', artboard: 'a1', path: [0, 1], changes: { text: 'Hola' } })
  assert.deepEqual(opNodo(3, 10.4, 20.6), [{ op: 'set', path: '/nodes/3/x', value: 10 }, { op: 'set', path: '/nodes/3/y', value: 21 }])
  assert.equal(miniatura({ title: 'T', bullets: ['a', 'b'] }).lines, 2)
  assert.equal(miniatura({}).title, '—')
  assert.deepEqual(TYPES, ['docs', 'slides', 'design', 'data', 'whiteboard', 'sheet', 'page'])
})
