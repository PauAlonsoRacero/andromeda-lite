import test from 'node:test'
import assert from 'node:assert/strict'
import { COLOR_THEMES, DEFAULT_COLOR_THEME, LEGACY_THEME_IDS, migrateThemeId, themeVars } from '../src/services/colorthemes.js'

test('el predeterminado es el degradado de Andromeda y va primero', () => {
  assert.equal(DEFAULT_COLOR_THEME, 'andromeda')
  assert.equal(COLOR_THEMES[0].id, 'andromeda')
  assert.deepEqual(COLOR_THEMES[0].orbs, ['#f0795f', '#c87bd8', '#5b78f5'])
  assert.equal(COLOR_THEMES[0].accent, 'andromeda')
})
test('ningún id conserva el nombre de macOS y los antiguos migran a uno existente', () => {
  const ids = COLOR_THEMES.map(c => c.id)
  for (const old of ['sequoia', 'sonoma', 'ventura', 'monterey', 'bigsur', 'catalina', 'mojave', 'tahoe']) assert.ok(!ids.includes(old))
  for (const [old, nw] of Object.entries(LEGACY_THEME_IDS)) { assert.ok(ids.includes(nw)); assert.equal(migrateThemeId(old), nw) }
  assert.equal(migrateThemeId('none'), 'andromeda')
  assert.equal(migrateThemeId('emerald'), 'emerald')
})
test('todos tiñen en claro y oscuro', () => {
  for (const c of COLOR_THEMES) for (const m of ['dark', 'light']) assert.match(themeVars(c.id, m)['--bg-0'], /^hsl\(/)
})

test('Grafito: gris neutro estilo macOS (sin tinte), más claro que el negro en oscuro y sin subir saturación en claro', () => {
  const g = COLOR_THEMES.find(c => c.id === 'graphite')
  assert.ok(g && g.neutral && g.s <= 4)
  const lum = (v) => Number(v.match(/(\d+(?:\.\d+)?)%\s*(?:\/|\))/)[1])
  const dark = themeVars('graphite', 'dark'), andro = themeVars('andromeda', 'dark')
  assert.ok(lum(dark['--bg-0']) > lum(andro['--bg-0']))                       // grafito, no negro
  const light = themeVars('graphite', 'light')
  assert.match(light['--bg-0'], /hsl\(240 3% 91%\)/)                           // saturación base, sin el +8 del resto
  assert.equal(g.accent, 'graphite')
})

test('Plano: sin degradado (flat), gris neutro liso, acento azul; el resto de temas no son planos', () => {
  const p = COLOR_THEMES.find(c => c.id === 'plain')
  assert.ok(p && p.flat && p.neutral && p.s === 0 && p.accent === 'blue')
  assert.equal(COLOR_THEMES.filter(c => c.flat).length, 1)
  for (const m of ['dark', 'light']) {
    const v = themeVars('plain', m)
    for (const k of ['--bg-0', '--bg-1', '--bg-2', '--glass', '--glass-bright', '--titlebar-bg', '--sidebar-bg']) assert.ok(v[k], `${m} ${k}`)
    assert.match(v['--bg-0'], /^hsl\(0 0% /)                                    // gris puro, sin matiz ni saturación
  }
  // casi opaco: el «cristal» del tema plano no deja ver nada detrás
  const alpha = (s) => Number((s.match(/\/ ([\d.]+)\)/) || [, 1])[1])
  assert.ok(alpha(themeVars('plain', 'dark')['--glass']) >= 0.7 && alpha(themeVars('plain', 'light')['--glass']) >= 0.7)
})
test('isFlatTheme: solo «plain»', async () => {
  const { isFlatTheme } = await import('../src/services/colorthemes.js')
  assert.equal(isFlatTheme('plain'), true)
  assert.equal(isFlatTheme('graphite'), false)
  assert.equal(isFlatTheme('andromeda'), false)
  assert.equal(isFlatTheme('nope'), false)
})
