import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { noise, along, frontAt, cellAlpha } from '../src/services/pixelWipe.js'
import { wipeRamp } from '../src/services/pixelShader.js'
import { align, energy, morph, prepare } from '../src/services/iconMorph.js'
import { nearestLevel, spring, stepLevel } from '../src/services/powerSlider.js'

const src = (p) => readFileSync(new URL('../src/' + p, import.meta.url), 'utf8')

test('Barrido: el ruido es estable por clave y queda entre 0 y 1', () => {
  assert.deepEqual(noise('a', 60), noise('a', 60))
  assert.notDeepEqual(noise('a', 60), noise('b', 60))
  assert.ok(noise('a', 400).every(v => v >= 0 && v < 1))
})
test('Barrido: ningún bloque a la vista al empezar ni al terminar, y todos pasan por medio', () => {
  for (const [w, h] of [[760, 40], [324, 260], [60, 400]]) {
    for (const [x, y] of [[0, 0], [w, 0], [0, h], [w, h], [w / 2, h / 2]]) {
      const p = along(x, y, w, h)
      assert.ok(p >= -1e-9 && p <= 1 + 1e-9)
      for (const n of [0, .5, .999]) {
        assert.equal(cellAlpha(frontAt(1), p, n), 0)
        assert.ok(Array.from({ length: 200 }, (_, i) => cellAlpha(frontAt(i / 200), p, n)).some(a => a >= .5))
      }
    }
  }
  assert.equal(cellAlpha(frontAt(0), 0, .5), 0)
})
test('Deslizador: cae en el nivel disponible más cercano y el teclado salta los que faltan', () => {
  assert.equal(nearestLevel(1.6, [true, true, true, true]), 2)
  assert.equal(nearestLevel(2, [true, false, false, true]), 3)
  assert.equal(nearestLevel(1.5, [true, false, false, true]), 0)
  assert.equal(nearestLevel(1, [false, false, false, false]), -1)
  assert.equal(stepLevel('ArrowRight', 0, [true, false, true, true]), 2)
  assert.equal(stepLevel('ArrowLeft', 0, [true, true, true, true]), 0)
  assert.equal(stepLevel('End', 0, [true, true, true, false]), 2)
  assert.equal(stepLevel('a', 1, [true, true, true, true]), null)
})
test('Las rayitas no ofrecen pasos ni editar desde un turno', () => {
  assert.doesNotMatch(src('components/TurnRail.jsx'), /ui13\.(steps|editHere)|forkConversation/)
})
test('Añadir imágenes está dentro de Adjuntar', () => {
  const chat = src('components/Chat.jsx')
  const attach = chat.slice(chat.indexOf("{id:'attach'"), chat.indexOf("{id:'local'"))
  assert.match(attach, /id:'images'/)
  assert.equal(chat.split("id:'images'").length, 2)
})

test('Barrido: la rampa sale del acento, cambia de color y vale en claro y oscuro', () => {
  for (const light of [false, true]) {
    const ramp = wipeRamp('#7b78e5', light)
    assert.equal(ramp.length, 5)
    assert.ok(ramp.flat().every(v => v >= 0 && v <= 1))
    assert.equal(new Set(ramp.map(String)).size, 5)
    assert.ok(Math.abs(ramp[2][0] - 0x7b / 255) < .02)
  }
  assert.notDeepEqual(wipeRamp('#7b78e5')[3], wipeRamp('#30b060')[3])
})

const circle = (r, cx = 12, cy = 12) => Array.from({ length: 65 }, (_, i) => [cx + r * Math.cos(i / 64 * 2 * Math.PI), cy + r * Math.sin(i / 64 * 2 * Math.PI)])
const bar = (x, y, size) => Array.from({ length: 65 }, (_, i) => [x, y + size * i / 64])
const points = (d) => d.split(/[ML]/).filter(Boolean).map(p => p.split(' ').map(Number))

test('Transmutación: quieta en cada nivel, continua en medio y sin hundirse', () => {
  const steps = prepare([[circle(8)], [circle(6)], [bar(12, 4, 16)]], [[[0, 0]], [[0, 0]]])
  for (const level of [0, 1, 2]) { assert.equal(morph(steps, level), null); assert.ok(energy(level) < 1e-9) }
  let before
  for (let at = .2; at < .8; at += .01) {
    const line = points(morph(steps, at))
    const radius = Math.sqrt(line.reduce((s, [x, y]) => s + (x - 12) ** 2 + (y - 12) ** 2, 0) / line.length)
    assert.ok(radius > 5.9 && radius < 8.1, `radio ${radius} en ${at}`)
    if (before) assert.ok(Math.max(...line.map((p, i) => Math.hypot(p[0] - before[i][0], p[1] - before[i][1]))) < 1)
    before = line
  }
  assert.ok(points(morph(steps, 1.5)).flat().every(Number.isFinite))
})
test('Transmutación: los trazos cerrados se emparejan por el punto más cercano', () => {
  const a = circle(5), b = [...a.slice(20, 64), ...a.slice(0, 21)]
  assert.ok(align(a, b).every((p, i) => Math.hypot(p[0] - a[i][0], p[1] - a[i][1]) < 1e-6))
})
test('Deslizador: el muelle llega y se para igual a 60 que a 120 Hz', () => {
  for (const firm of [true, false]) {
    const run = (hz) => { let s = { at: 0, speed: 0 }, n = 0; while (!s.done && n < hz * 3) { s = spring(s.at, s.speed, 3, 1 / hz, firm); n++ } return { ...s, time: n / hz } }
    const [slow, fast] = [run(60), run(120)]
    assert.equal(slow.at, 3); assert.equal(fast.at, 3)
    assert.ok(slow.time < 1 && Math.abs(slow.time - fast.time) < .05)
  }
})

test('Texto nuevo: las palabras se forman de arriba abajo y no dura más de dos segundos', async () => {
  const { wordDelay } = await import('../src/services/rewriteText.js')
  for (const lines of [1, 3, 7]) {
    const at = Array.from({ length: lines }, (_, i) => [wordDelay(0, i / lines, lines), wordDelay(1, i / lines, lines)])
    at.forEach(([start, end], i) => { assert.ok(end > start); if (i) assert.ok(start >= at[i - 1][1]) })
    assert.ok(at.at(-1)[1] + 720 < 2000)
  }
})
