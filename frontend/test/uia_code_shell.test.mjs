// UI-A: cabecera del panel derecho de Code (pestañas que nunca se solapan), «+» y estado de carpeta desaparecida.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { tabWidth, fitTabs, addablePanes, folderState, PANEL_TABS } from '../src/services/codeLayout.js'

const src = (p) => readFileSync(new URL(`../src/${p}`, import.meta.url), 'utf8')
const w = () => 100

test('fitTabs: todo cabe → sin desbordamiento', () => {
  assert.deepEqual(fitTabs(['a', 'b'], 'a', 500, w), { shown: ['a', 'b'], overflow: [] })
  assert.deepEqual(fitTabs(['a', 'b'], 'a', Infinity, w).overflow, [])
})

test('fitTabs: lo que no cabe va al menú y la activa siempre se ve', () => {
  const r = fitTabs(['a', 'b', 'c', 'd', 'e'], 'a', 340, w)
  assert.deepEqual(r.shown, ['a', 'b', 'c'])
  assert.deepEqual(r.overflow, ['d', 'e'])
  const r2 = fitTabs(['a', 'b', 'c', 'd', 'e'], 'e', 340, w)
  assert.ok(r2.shown.includes('e'))
  assert.equal(r2.shown.length + r2.overflow.length, 5)
  assert.ok(r2.shown.length * 102 + 32 <= 340)
})

test('fitTabs: ancho mínimo → al menos la activa', () => {
  assert.deepEqual(fitTabs(['a', 'b'], 'b', 10, w).shown, ['b'])
  assert.deepEqual(fitTabs([], null, 10, w), { shown: [], overflow: [] })
})

test('tabWidth crece con el texto', () => {
  assert.ok(tabWidth('Vista previa') > tabWidth('Git'))
  assert.equal(tabWidth(''), 36)
})

test('addablePanes: sin carpeta solo los que no la necesitan; nunca los ya abiertos', () => {
  assert.deepEqual(addablePanes(['terminal'], null), ['preview', 'envs', 'run', 'context'])
  assert.deepEqual(addablePanes([], 'f1'), PANEL_TABS)
  assert.ok(!addablePanes(['files'], 'f1').includes('files'))
})

test('folderState: carpeta desaparecida o temporal del selftest → gone (se pide elegir otra)', () => {
  assert.equal(folderState(null), 'none')
  assert.equal(folderState({ path: '/Users/p/app', name: 'app' }), 'ready')
  assert.equal(folderState({ path: '/Users/p/app', name: 'app', exists: false }), 'gone')
  assert.equal(folderState({ path: '/private/var/folders/x/T/andromeda-selftest-git-1-wt-zz', name: 'andromeda-selftest-git-1-wt-zz' }), 'gone')
})

test('UI-A: el panel usa la cabecera única (pestañas que no encogen, «+», ampliar, cerrar) y los componentes base', () => {
  const cp = src('components/CodePanel.jsx')
  for (const x of [/fitTabs\(/, /class="ui-tabs code-tabs"/, /data-testid="code-panel-add"/, /data-testid="code-panel-expand"/, /data-testid="code-panel-close"/, /<ItemMenu kind="code-add"/, /<ItemMenu kind="code-more"/]) assert.match(cp, x)
  assert.doesNotMatch(src('styles/ui12.css'), /\.code-tabs \{[^}]*grid-template-columns/)   // la rejilla que encogía las pestañas hasta solaparlas
  assert.match(src('styles/code-clean.css'), /\.code-cbar \{[^}]*flex-wrap: nowrap/)        // la fila bajo el compositor es siempre UNA línea
  assert.match(src('components/CodeStart.jsx'), /folderState\(/)
  assert.match(src('components/TopBar.jsx'), /class="topbar"/)
  assert.doesNotMatch(src('styles/index.css'), /body\.design-11 header button \{/)          // ya no se pone cápsula a todo botón de cualquier <header>
  const b = src('styles/buttons.css')
  for (const c of ['.ui-icon-btn', '.ui-tabs', '.ui-tab', '.ui-chip', '.ui-menu', '.ui-menu-item']) assert.ok(b.includes(c), c)
})

test('una carpeta temporal seleccionada y existente es válida', () => {
  assert.equal(folderState({ path: '/private/var/folders/x/T/demo', name: 'demo', exists: true }), 'ready')
})
