import test from 'node:test'
import assert from 'node:assert/strict'
import { normalize, setZone, toggleMax, resize, moveFloat, keyAction, reserve, externalUrl, DEFAULTS, LIMITS } from '../src/services/dock.js'

test('PANE-01: normalizar tolera basura y recorta tamaños', () => {
  assert.deepEqual(normalize(null), { ...normalize({}), }); assert.equal(normalize('x').zone, 'right')
  const s = normalize({ zone: 'nube', tab: 'x', right: { w: 99999 }, bottom: { h: -5 }, float: { x: 99999, y: -9, w: 1, h: 99999 }, open: 1 }, 1000, 700)
  assert.equal(s.zone, 'right'); assert.equal(s.tab, 'terminal'); assert.equal(s.open, true)
  assert.equal(s.right.w, LIMITS.rightW[1]); assert.equal(s.bottom.h, LIMITS.bottomH[0])
  assert.equal(s.float.w, LIMITS.floatW[0]); assert.equal(s.float.h, LIMITS.floatH[1]); assert.ok(s.float.x <= 920 && s.float.y >= 0)
})
test('PANE-01: mover entre zonas, maximizar y restaurar a donde estaba', () => {
  let s = normalize({ open: true, zone: 'bottom' })
  s = setZone(s, 'float'); assert.equal(s.zone, 'float')
  s = toggleMax(s); assert.equal(s.zone, 'max'); assert.equal(s.prev, 'float')
  s = toggleMax(s); assert.equal(s.zone, 'float')
  assert.equal(setZone(s, 'otra'), s)
})
test('PANE-01: redimensionar por zona con límites y mover el flotante sin salirse', () => {
  let s = normalize({ open: true })
  assert.equal(resize(s, 'right', -100).right.w, DEFAULTS.right.w + 100)          // arrastrar a la izquierda ensancha
  assert.equal(resize(s, 'right', 5000).right.w, LIMITS.rightW[0])
  assert.equal(resize(s, 'bottom', 0, -50).bottom.h, DEFAULTS.bottom.h + 50)
  s = moveFloat(s, 5000, 5000, 1000, 700); assert.deepEqual([s.float.x, s.float.y], [920, 640])
  assert.equal(resize(s, 'max', 10, 10), s)
})
test('PANE-01: atajos', () => {
  assert.equal(keyAction({ ctrlKey: true, key: '`' }), 'toggle'); assert.equal(keyAction({ metaKey: true, code: 'Backquote' }), 'toggle')
  assert.equal(keyAction({ ctrlKey: true, shiftKey: true, key: 'M' }), 'max')
  assert.equal(keyAction({ key: '`' }), null); assert.equal(keyAction({ ctrlKey: true, altKey: true, key: '`' }), null)
})
test('PANE-01: el panel acoplado reserva espacio; cerrado o flotante, no', () => {
  assert.deepEqual(reserve(normalize({ open: true, zone: 'right' })), { right: 460, bottom: 0 })
  assert.deepEqual(reserve(normalize({ open: true, zone: 'bottom' })), { right: 0, bottom: 300 })
  assert.deepEqual(reserve(normalize({ open: true, zone: 'float' })), { right: 0, bottom: 0 })
  assert.deepEqual(reserve(normalize({ open: false, zone: 'right' })), { right: 0, bottom: 0 })
})
test('PANE-01: la ventana externa solo abre el origen de la app', () => {
  assert.equal(externalUrl('http://127.0.0.1:8771/x?y=1', 'terminal', 'abcdef012345'), 'http://127.0.0.1:8771/?dock=terminal&term=abcdef012345')
  assert.equal(externalUrl('http://127.0.0.1:8771', 'raro', '../../etc'), 'http://127.0.0.1:8771/?dock=terminal')
  assert.equal(externalUrl('file:///etc', 'files'), null); assert.equal(externalUrl('javascript:1', 'files'), null); assert.equal(externalUrl('no-url', 'files'), null)
})
