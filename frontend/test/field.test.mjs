// UI2 16-dic: «Andromeda Field» (services/field.js) — catálogo, colorimetría OKLCH, bucle, estela y cristal.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { FIELD_IDS, FIELD_STYLES, LEGACY_FIELD, normalizeField, fieldStops, hueLerp, hexToOklch, oklchToLinear, huesFromTheme,
         ANDROMEDA_HUES, cssGradient, trailPush, trailUniform, TRAIL_MAX, TRAIL_LIFE, loopPhase, FRAG } from '../src/services/field.js'
import { i18nText } from './_i18n_text.mjs'

test('cinco estilos sobrios con id y código únicos; los antiguos (y el estriado) pasan a uno nuevo', () => {
  assert.equal(FIELD_STYLES.length, 5)
  assert.equal(new Set(FIELD_IDS).size, 5)
  assert.deepEqual(FIELD_STYLES.map(s => s.code), [0, 1, 2, 3, 4])
  assert.equal(normalizeField('fluted'), 'dusk')
  for (const old of ['bands', 'orbs', 'waves', 'aurora', 'mesh', 'ripples', 'nebula', 'lava', 'chroma', 'stars', 'fluted']) {
    assert.ok(FIELD_IDS.includes(LEGACY_FIELD[old]), old)
    assert.equal(normalizeField(old), LEGACY_FIELD[old])
  }
  assert.equal(normalizeField('nope'), 'dusk')
  assert.equal(normalizeField('ascii'), 'ascii')
})

test('el tono va por el arco corto: pizarra 250 → cobre 48 pasa por ciruela, no por verde', () => {
  const mid = hueLerp(250, 48, 0.5)
  assert.ok(mid > 300 && mid < 340, `centro ${mid}`)
  assert.ok(Math.abs(hueLerp(10, 350, 0.5) - 0) < 1e-9 || Math.abs(hueLerp(10, 350, 0.5) - 360) < 1e-9)
})

test('el degradado no pasa por gris: el centro conserva croma y las paradas son válidas', () => {
  const stops = fieldStops(ANDROMEDA_HUES, 'dark')
  assert.equal(stops.length, 5)
  for (const c of stops) for (const v of c) assert.ok(v >= 0 && v <= 1)
  // croma del centro, medido de vuelta en OKLCH desde sRGB
  const toHex = (rgb) => '#' + rgb.map(x => Math.round(Math.min(1, Math.max(0, x <= 0.0031308 ? 12.92 * x : 1.055 * x ** (1 / 2.4) - 0.055)) * 255).toString(16).padStart(2, '0')).join('')
  const [, C] = hexToOklch(toHex(stops[2]))
  assert.ok(C > 0.026 && C < 0.036, `croma del centro ${C}`)
  // arriba más azul que abajo, abajo más cálido
  assert.ok(stops[0][2] > stops[0][0] && stops[4][0] > stops[4][2])
  // incógnito: sin croma
  for (const c of fieldStops(ANDROMEDA_HUES, 'dark', true)) assert.ok(Math.abs(c[0] - c[2]) < 0.002)
  // claro: más luminoso que oscuro
  assert.ok(fieldStops(ANDROMEDA_HUES, 'light')[2][1] > stops[2][1])
})

test('OKLCH ida y vuelta', () => {
  const [L, C, h] = hexToOklch('#c45b31')
  const back = oklchToLinear([L, C, h])
  assert.ok(back.every(v => v >= 0 && v <= 1))
  assert.ok(h > 30 && h < 60)
})

test('los tonos salen del tema; Andromeda conserva su colorimetría', () => {
  assert.deepEqual(huesFromTheme('andromeda', ['#f0795f', '#c87bd8', '#5b78f5']), ANDROMEDA_HUES)
  const h = huesFromTheme('emerald', ['#2fb68a', '#3a7ca5', '#9bd36a'])
  assert.equal(h.length, 3)
  assert.ok(h.every(x => x >= 0 && x < 360))
  assert.match(cssGradient(), /^linear-gradient\(180deg in oklch, oklch\(/)
})

test('bucle perfecto: la fase del final es la del principio', () => {
  for (const s of FIELD_STYLES) {
    assert.ok(Math.abs(loopPhase(0, s.period) - loopPhase(s.period, s.period)) < 1e-9)
    assert.ok(Math.abs(loopPhase(s.period * 3, s.period)) < 1e-9)
  }
  // el shader solo usa la fase con múltiplos enteros (orbit(r, k, …) con k entero)
  for (const m of FRAG.matchAll(/orbit\([\d.]+, ([\d.]+),/g)) assert.equal(Number(m[1]) % 1, 0)
})

test('estela del cursor: espaciado, tope y caducidad', () => {
  let l = []
  for (let i = 0; i < 40; i++) l = trailPush(l, i * 30, 0, i * 0.01)
  assert.ok(l.length <= TRAIL_MAX)
  const same = trailPush(l, l.at(-1).x + 1, 0, l.at(-1).t + 0.01)
  assert.equal(same, l)                                // movimiento mínimo: no se añade
  const u = trailUniform(l, l.at(-1).t + TRAIL_LIFE + 1)
  assert.equal(u.n, 0)                                  // todo caducado
  const v = trailUniform(l, l.at(-1).t)
  assert.ok(v.n > 0 && v.data[(v.n - 1) * 4 + 3] === 1)
})

test('ronda 4: refracción localizada y centro de lectura', () => {
  assert.ok(FRAG.includes('uLens') && FRAG.includes('scene(uv-offset'))
  assert.match(FRAG, /float calm\(vec2 uv, float aspect\)/)
  assert.ok(FRAG.includes('glow*edge'))
})

test('cada estilo tiene miniatura y textos en los 6 idiomas; ya no quedan fondos antiguos', () => {
  const css = readFileSync(new URL('../src/styles/andromeda2.css', import.meta.url), 'utf8')
  const i18n = i18nText()
  for (const id of FIELD_IDS) {
    assert.ok(css.includes(`.a2-thumb-${id}`), `miniatura ${id}`)
    assert.equal(i18n.split(`'bgf.${id}':`).length - 1, 6, `i18n ${id}`)
    assert.equal(i18n.split(`'bgf.${id}_d':`).length - 1, 6, `i18n ${id}_d`)
  }
  const app = readFileSync(new URL('../src/App.jsx', import.meta.url), 'utf8')
  for (const old of ['bg-bands', 'bg-orbs', 'bg-waves', 'ambient12', 'BgExtra', 'BgCanvas']) assert.ok(!app.includes(old), old)
})

test('la barra de progreso fijada: soltarla se anima igual que fijarla (regresión UI2)', () => {
  const sp = readFileSync(new URL('../src/components/SidePanel.jsx', import.meta.url), 'utf8')
  assert.match(sp, /pa\.onfinish = pa\.oncancel = \(\) => \{ if \(padAnim === pa\) padAnim = null \}/)
})
