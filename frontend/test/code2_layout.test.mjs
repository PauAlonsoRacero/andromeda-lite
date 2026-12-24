// Code como Claude Code: lógica pura de la cabecera, los paneles internos y las carpetas recientes.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { PANEL_TABS, PANE_ICON, closePane, panelWidthFor, isTempFolder, tildePath, recentFolders, PANEL_MIN, CHAT_MIN } from '../src/services/codeLayout.js'
import { readFileSync } from 'node:fs'
// Icon.jsx lleva JSX: se leen las claves de ICON_PATHS del fuente
const iconSrc = readFileSync(new URL('../src/components/Icon.jsx', import.meta.url), 'utf8')
const ICON_PATHS = Object.fromEntries([...iconSrc.slice(iconSrc.indexOf('ICON_PATHS'), iconSrc.indexOf('}', iconSrc.indexOf('ICON_PATHS'))).matchAll(/^\s*(\w+):/gm)].map(m => [m[1], true]))

test('todos los paneles tienen icono real', () => {
  for (const k of PANEL_TABS) assert.ok(ICON_PATHS[PANE_ICON[k]], `sin icono para ${k}`)
})

test('la X cierra el panel y no vuelve solo', () => {
  assert.deepEqual(closePane({ pinned: ['changes'], dismissed: [], tab: 'changes' }, 'changes'), { pinned: [], dismissed: ['changes'], tab: null })
})

test('el panel nunca se sale: el ancho se limita con el área de Code y deja 480 px a la conversación', () => {
  assert.equal(panelWidthFor(700, 1000), 1000 - CHAT_MIN)
  assert.equal(panelWidthFor(380, 1600), 380)
  assert.equal(panelWidthFor(900, 600), PANEL_MIN)                        // ventana estrecha: el mínimo (CSS lo recorta con max-width)
  assert.equal(panelWidthFor(380, 0), 380)
})

test('carpetas recientes: sin temporales ni autopruebas; ruta con «~»; existentes primero', () => {
  assert.ok(isTempFolder({ path: '/private/var/folders/sz/x/T/andromeda-selftest-git-1' }))
  assert.ok(isTempFolder({ path: '/tmp/pytest-of-pau/x' }))
  assert.ok(isTempFolder({ path: '/Users/pau/Code/x', name: 'andromeda-selftest-abc' }))
  assert.ok(isTempFolder({ path: 'C:\\Users\\pau\\AppData\\Local\\Temp\\x' }))
  assert.ok(!isTempFolder({ path: '/Users/pau/Downloads/andromeda-lite-1.2-beta' }))
  assert.equal(tildePath('/Users/pau/Downloads/x'), '~/Downloads/x')
  assert.equal(tildePath('/home/ana/proj'), '~/proj')
  assert.equal(tildePath('/srv/app'), '/srv/app')
  assert.equal(tildePath('/opt/home/x/y', '/opt/home/x'), '~/y')
  const r = recentFolders([{ path: '/tmp/a' }, { path: '/Users/p/b', exists: false }, { path: '/Users/p/c' }], 5)
  assert.deepEqual(r.map(f => f.path), ['/Users/p/c', '/Users/p/b'])
})
