import test from 'node:test'
import assert from 'node:assert/strict'
import { parseHex, toHex, lerpHex, easeInOut, tweenAccent } from '../src/services/accenttween.js'

test('hex ↔ rgb', () => {
  assert.deepEqual(parseHex('#0a7cff'), [10, 124, 255])
  assert.equal(parseHex('azul'), null)
  assert.equal(toHex([10, 124, 255]), '#0a7cff')
})
test('lerp: extremos exactos y punto medio', () => {
  assert.equal(lerpHex('#000000', '#ffffff', 0), '#000000')
  assert.equal(lerpHex('#000000', '#ffffff', 1), '#ffffff')
  assert.equal(lerpHex('#000000', '#ffffff', 0.5), '#808080')
})
test('la curva empieza y acaba en el mismo sitio que sus extremos', () => {
  assert.equal(easeInOut(0), 0); assert.equal(easeInOut(1), 1)
  assert.ok(easeInOut(0.25) < 0.25 && easeInOut(0.75) > 0.75)
})
test('tween: acaba SIEMPRE en el valor final exacto (sin salto) y pasa por valores intermedios', () => {
  let t = 0; const seen = []; const q = []
  tweenAccent('#000000', '#ffffff', 100, (v) => seen.push(v), (f) => { q.push(f); return q.length }, () => t)
  while (q.length) { t += 20; q.shift()() }
  assert.equal(seen.at(-1), '#ffffff')
  assert.ok(seen.length >= 4 && seen.slice(0, -1).every((v) => v !== '#ffffff'))
})
test('mismo color o color no válido: aplica el destino de una vez', () => {
  const seen = []
  tweenAccent('#111111', '#111111', 100, (v) => seen.push(v), () => 1, () => 0)
  tweenAccent('rojo', '#222222', 100, (v) => seen.push(v), () => 1, () => 0)
  assert.deepEqual(seen, ['#111111', '#222222'])
})
