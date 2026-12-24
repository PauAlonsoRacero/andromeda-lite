import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { resolveTheme, cleanThemeMode, cleanTri, cleanTextScale, readSystemPrefs, resolvePrefs, applyPrefs, applyDisplay,
         screenKey, watchDisplay, watchSystemPrefs, restoreBounds } from '../src/services/display.js'
import { createRefreshTracker } from '../src/services/motion.js'

const fakeDoc = () => { const style = {}; return { documentElement: { dataset: {}, style: { setProperty: (k, v) => { style[k] = v }, removeProperty: (k) => { delete style[k] } } }, style } }

test('tema: system sigue al SO, override manda, valor raro cae al ajuste anterior', () => {
  assert.equal(resolveTheme('system', true), 'dark'); assert.equal(resolveTheme('system', false), 'light')
  assert.equal(resolveTheme('light', true), 'light'); assert.equal(resolveTheme('dark', false), 'dark')
  assert.equal(resolveTheme(cleanThemeMode(undefined), false, 'light'), 'light')       // sin override: tema de siempre
  assert.equal(resolveTheme('legacy', true, 'macos'), 'dark')
})

test('limpieza de valores: nunca fuera de rango', () => {
  assert.equal(cleanTri('on'), 'on'); assert.equal(cleanTri('x'), 'system')
  assert.equal(cleanTextScale(1.5), 1.5); assert.equal(cleanTextScale(5), 1); assert.equal(cleanTextScale('a'), 1)
})

test('readSystemPrefs: sin matchMedia todo falso; con él, refleja cada consulta', () => {
  assert.deepEqual(readSystemPrefs({}), { dark: false, reduceMotion: false, contrastMore: false, forcedColors: false, reduceTransparency: false })
  const on = new Set(['(prefers-reduced-motion: reduce)', '(forced-colors: active)'])
  const r = readSystemPrefs({ matchMedia: (q) => ({ matches: on.has(q) }) })
  assert.equal(r.reduceMotion, true); assert.equal(r.forcedColors, true); assert.equal(r.dark, false)
  assert.equal(readSystemPrefs({ matchMedia: () => { throw new Error('x') } }).dark, false)
})

test('resolvePrefs: el SO manda salvo override; forced-colors/contraste fuerzan menos transparencia y menos efectos', () => {
  const sys = { dark: true, reduceMotion: true, contrastMore: false, forcedColors: false }
  let r = resolvePrefs({ reduceMotion: 'system' }, sys)
  assert.equal(r.reduceMotion, true); assert.equal(r.lowEffects, true); assert.deepEqual(r.reasons, ['motion'])
  r = resolvePrefs({ reduceMotion: 'off' }, sys); assert.equal(r.reduceMotion, false); assert.equal(r.lowEffects, false)
  r = resolvePrefs({ contrast: 'on' }, {}); assert.equal(r.contrastMore, true); assert.equal(r.reduceTransparency, true)
  r = resolvePrefs({ transparency: 'off', contrast: 'off' }, { forcedColors: true }); assert.equal(r.forcedColors, true); assert.equal(r.reduceTransparency, true)
  r = resolvePrefs({}, {}, { onBattery: true }); assert.equal(r.lowEffects, true); assert.deepEqual(r.reasons, ['battery'])
  assert.equal(resolvePrefs({ theme: 'system' }, { dark: false }).theme, 'light')
  assert.equal(resolvePrefs({}, {}).textScale, 1)
})

test('applyPrefs escribe y retira atributos en <html>', () => {
  const d = fakeDoc()
  applyPrefs(d, resolvePrefs({ contrast: 'on', reduceMotion: 'on' }, {}))
  const ds = d.documentElement.dataset
  assert.equal(ds.reduceMotion, '1'); assert.equal(ds.contrast, 'more'); assert.equal(ds.lowEffects, '1'); assert.equal(ds.reduceTransparency, '1')
  applyPrefs(d, resolvePrefs({ contrast: 'off', reduceMotion: 'off' }, {}))
  assert.equal('reduceMotion' in ds, false); assert.equal('contrast' in ds, false); assert.equal('lowEffects' in ds, false)
})

test('applyDisplay compone escala de interfaz y de texto sin romper el contrato anterior', () => {
  const d = fakeDoc()
  const r = applyDisplay(d, { tier: '1080p', cssWidth: 1920, dpr: 1, cores: 8, memoryGb: 16 }, { uiScale: 1.25, textScale: 1.5 })
  assert.equal(r.scale, 1.875); assert.equal(d.style.zoom, '1.875')
  assert.equal(applyDisplay(d, { tier: '1080p', cssWidth: 1920, dpr: 1, cores: 8, memoryGb: 16 }, {}).scale, 1)
})

// ── Observación de pantalla ────────────────────────────────────────────────────────────────────────────────────────────────
function fakeWin(dpr = 1, screen = { width: 1920, height: 1080 }) {
  const listeners = {}, queries = []
  const win = {
    devicePixelRatio: dpr, screen,
    matchMedia(q) {
      const m = { q, handlers: new Set(), addEventListener: (_e, f) => m.handlers.add(f), removeEventListener: (_e, f) => m.handlers.delete(f) }
      queries.push(m); return m
    },
    addEventListener: (e, f) => { (listeners[e] ||= new Set()).add(f) }, removeEventListener: (e, f) => listeners[e]?.delete(f),
  }
  return { win, listeners, queries, active: () => queries.filter((m) => m.handlers.size) }
}

test('watchDisplay: se REARMA con el DPR nuevo tras cada cambio (2º y 3er monitor también avisan)', () => {
  const { win, active } = fakeWin(1)
  const seen = []
  const stop = watchDisplay(win, (i) => seen.push(i.dpr))
  assert.equal(active().length, 1); assert.equal(active()[0].q, '(resolution: 1dppx)')
  win.devicePixelRatio = 2; [...active()[0].handlers].forEach((f) => f())
  assert.deepEqual(seen, [2]); assert.equal(active().length, 1); assert.equal(active()[0].q, '(resolution: 2dppx)')   // rearmado
  win.devicePixelRatio = 1.5; [...active()[0].handlers].forEach((f) => f())
  assert.deepEqual(seen, [2, 1.5])
  stop(); assert.equal(active().length, 0)
})

test('watchDisplay: mover a otra pantalla con mismo DPR se detecta por resize/focus; sin cambio no avisa', () => {
  const { win, listeners } = fakeWin(1)
  let n = 0
  watchDisplay(win, () => { n++ })
  listeners.focus.forEach((f) => f()); assert.equal(n, 0)
  win.screen = { width: 2560, height: 1440 }; listeners.resize.forEach((f) => f()); assert.equal(n, 1)
  listeners.resize.forEach((f) => f()); assert.equal(n, 1)
  assert.notEqual(screenKey(win), screenKey({ devicePixelRatio: 1, screen: { width: 1920, height: 1080 } }))
})

test('watchDisplay sin matchMedia no revienta; watchSystemPrefs avisa y se desuscribe', () => {
  assert.doesNotThrow(() => watchDisplay({ devicePixelRatio: 1 })())
  const { win, queries } = fakeWin()
  let got = null
  const stop = watchSystemPrefs(win, (p) => { got = p })
  assert.equal(queries.length, 5)
  queries[0].handlers.forEach((f) => f()); assert.ok(got && 'dark' in got)
  stop(); assert.ok(queries.every((m) => m.handlers.size === 0))
})

test('refresco: el máximo solo vale para la pantalla actual', () => {
  const t = createRefreshTracker()
  assert.equal(t.observe(120, 'A'), 120); assert.equal(t.observe(30, 'A'), 120)       // medida baja en ventana oculta no rebaja
  assert.equal(t.observe(60, 'B'), 60)                                               // otro monitor: no hereda 120
  assert.equal(t.observe(NaN, 'C'), 60); assert.equal(t.value, 60)
})

// ── Límites de ventana ─────────────────────────────────────────────────────────────────────────────────────────────────────
const A = { x: 0, y: 0, width: 1920, height: 1040, primary: true }
const B = { x: 1920, y: 0, width: 1280, height: 720 }

test('restoreBounds: dentro del área visible no cambia', () => {
  const r = restoreBounds({ x: 100, y: 100, width: 1000, height: 700 }, [A, B])
  assert.equal(r.changed, false); assert.deepEqual([r.x, r.y, r.width, r.height], [100, 100, 1000, 700])
})
test('restoreBounds: monitor quitado → al principal y entera dentro', () => {
  const r = restoreBounds({ x: 2500, y: 100, width: 1000, height: 700 }, [A])
  assert.equal(r.moved_to_primary, true); assert.equal(r.changed, true)
  assert.ok(r.x >= 0 && r.x + r.width <= 1920 && r.y >= 0 && r.y + r.height <= 1040)
})
test('restoreBounds: se queda en el monitor con más solape y se recorta al área', () => {
  const r = restoreBounds({ x: 2000, y: 50, width: 2000, height: 900 }, [A, B])
  assert.equal(r.width, 1280); assert.equal(r.height, 720); assert.ok(r.x >= 1920 && r.x + r.width <= 3200); assert.ok(r.y + r.height <= 720)
})
test('restoreBounds: parcialmente fuera se mete dentro; datos inválidos → centrada en el principal; sin áreas → null', () => {
  const r = restoreBounds({ x: -500, y: -300, width: 800, height: 600 }, [A])
  assert.deepEqual([r.x, r.y], [0, 0])
  const c = restoreBounds({ x: NaN }, [B, A])
  assert.equal(c.changed, true); assert.deepEqual([c.x, c.y, c.width, c.height], [320, 120, 1280, 800])
  assert.equal(restoreBounds({ x: 1, y: 1, width: 5, height: 5 }, []), null)
  assert.equal(restoreBounds({ x: 1, y: 1, width: 5, height: 5 }, [{ x: 0, y: 0, width: 0, height: 0 }]), null)
})
test('restoreBounds: ventana pequeña sube al mínimo cuando cabe; área menor que el mínimo manda el área', () => {
  assert.equal(restoreBounds({ x: 0, y: 0, width: 100, height: 100 }, [A]).width, 640)
  assert.equal(restoreBounds({ x: 0, y: 0, width: 100, height: 100 }, [{ x: 0, y: 0, width: 500, height: 400 }]).width, 500)
})

test('CSS pmn-a11y: foco de reserva sin especificidad, forced-colors y reduce-motion presentes', () => {
  const css = readFileSync(new URL('../src/styles/pmn-a11y.css', import.meta.url), 'utf8')
  assert.match(css, /:where\([^)]*\):focus-visible/); assert.match(css, /@media \(forced-colors: active\)/)
  assert.match(css, /html\[data-reduce-motion="1"\]/); assert.match(css, /data-low-effects/)
  assert.doesNotMatch(css, /outline:\s*none/)                     // nunca se quita el indicador de foco
})
