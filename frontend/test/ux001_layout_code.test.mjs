// UX-001: Andromeda Code en tres columnas. Lógica pura (services/codeLayout.js) y lo que el código debe cumplir.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import {
  PANEL_TABS, PANEL_MIN, PANEL_MAX, CHAT_MIN, SESSIONS_W, visibleTabs, activeTab, tabKeyNav, clampPanel, dragWidth, keyWidth,
  showSessions, groupSessions, sessionStatus, commentKey, commentsMessage,
} from '../src/services/codeLayout.js'

const src = (p) => readFileSync(new URL(`../src/${p}`, import.meta.url), 'utf8')

test('UX-001: las pestañas del maestro están, en su orden', () => {
  assert.deepEqual(PANEL_TABS.slice(0, 6), ['changes', 'terminal', 'preview', 'files', 'tasks', 'plan'])
})

test('UX-001: sin carpeta no hay panel; con carpeta y sin contenido, ninguna pestaña (raíl)', () => {
  assert.deepEqual(visibleTabs({}), [])
  assert.deepEqual(visibleTabs({ folderId: null, checkpoints: 3, pinned: ['files'] }), [])
  assert.deepEqual(visibleTabs({ folderId: 'f1' }), [])
})

test('UX-001: cada pestaña aparece solo cuando tiene contenido, o si el usuario la abrió', () => {
  assert.deepEqual(visibleTabs({ folderId: 'f', checkpoints: 2 }), ['changes'])
  assert.deepEqual(visibleTabs({ folderId: 'f', selected: 0 }), ['changes'])
  assert.deepEqual(visibleTabs({ folderId: 'f', background: 1, ports: 1 }), ['terminal', 'preview'])
  assert.deepEqual(visibleTabs({ folderId: 'f', running: true, plan: 3 }), ['tasks', 'plan'])
  assert.deepEqual(visibleTabs({ folderId: 'f', pinned: ['git', 'files'] }), ['files', 'git'])
})

test('UX-001: la pestaña activa sigue a la elegida mientras exista', () => {
  assert.equal(activeTab('plan', ['changes', 'plan']), 'plan')
  assert.equal(activeTab('git', ['changes', 'plan']), 'changes')
  assert.equal(activeTab(null, []), null)
})

test('UX-001: tablist por teclado (flechas, Inicio, Fin, con vuelta)', () => {
  assert.equal(tabKeyNav('ArrowRight', 0, 3), 1)
  assert.equal(tabKeyNav('ArrowRight', 2, 3), 0)
  assert.equal(tabKeyNav('ArrowLeft', 0, 3), 2)
  assert.equal(tabKeyNav('Home', 2, 3), 0)
  assert.equal(tabKeyNav('End', 0, 3), 2)
  assert.equal(tabKeyNav('a', 0, 3), null)
  assert.equal(tabKeyNav('ArrowRight', 0, 0), null)
})

test('UX-001: el panel se redimensiona sin dejar el chat por debajo de 480 px', () => {
  assert.equal(clampPanel(10), PANEL_MIN)
  assert.equal(clampPanel(5000), PANEL_MAX)
  assert.equal(clampPanel('x'), clampPanel(380))
  // 1100 px con la columna de sesiones: 1100 - 232 - 480 = 388 de tope
  assert.equal(clampPanel(700, 1100, SESSIONS_W), 1100 - SESSIONS_W - CHAT_MIN)
  assert.equal(dragWidth(380, 800, 700, 1440, 0), 480)              // arrastrar 100 px a la izquierda ensancha
  assert.equal(keyWidth('ArrowLeft', 380, false), 396)
  assert.equal(keyWidth('ArrowRight', 380, true), 316)
  assert.equal(keyWidth('End', 500), PANEL_MIN)
  assert.equal(keyWidth('x', 500), null)
})

test('UX-001: la columna de sesiones solo si caben el chat mínimo y el panel (1100×700 y 1440×900)', () => {
  assert.equal(showSessions(1440, 380), true)
  assert.equal(showSessions(1100, 380), true)                     // 1100 - 380 - 232 = 488 ≥ 480
  assert.equal(showSessions(1000, 380), false)
  assert.equal(showSessions(1440, 0, false), false)
})

test('UX-001: sesiones agrupadas por proyecto y por estado, con búsqueda sin tildes', () => {
  const folders = [{ id: 'a', name: 'andromeda' }, { id: 'b', name: 'blog' }]
  const convs = [
    { id: '1', title: 'Arreglar menú', createdAt: '2026-11-18T10:00:00Z', code: { folderId: 'a' } },
    { id: '2', title: 'Diseño portada', createdAt: '2026-11-19T10:00:00Z', code: { folderId: 'b' } },
    { id: '3', title: 'Tests', createdAt: '2026-11-20T10:00:00Z', code: { folderId: 'a' } },
    { id: '4', title: 'Vieja', createdAt: '2026-11-01T10:00:00Z', code: {}, archived: true },
    { id: '5', title: 'Suelta', createdAt: '2026-11-17T10:00:00Z', code: {} },
  ]
  const p = groupSessions(convs, { folders })
  assert.deepEqual(p.map(g => g.label), ['andromeda', 'blog', ''])          // sin carpeta al final; archivadas fuera
  assert.deepEqual(p[0].items.map(c => c.id), ['3', '1'])                   // lo más reciente primero
  assert.deepEqual(groupSessions(convs, { folders, query: 'diseno' }).flatMap(g => g.items.map(c => c.id)), ['2'])
  assert.deepEqual(groupSessions(convs, { folders, query: 'BLOG' }).flatMap(g => g.items.map(c => c.id)), ['2'])
  const s = groupSessions(convs, { by: 'status', folders, activeId: '3', running: true, pendingIds: ['2'] })
  assert.deepEqual(s.map(g => g.key), ['running', 'review', 'idle'])
  assert.equal(sessionStatus({ id: '3' }, { activeId: '3', running: false }), 'idle')
})

test('UX-001: comentarios por línea → un mensaje para el agente, agrupado por archivo', () => {
  assert.equal(commentKey('a.js', 0, 3), 'a.js#0:3')
  assert.equal(commentKey('a.js', null, 3), 'a.js#f:3')
  assert.equal(commentsMessage([]), '')
  assert.equal(commentsMessage([{ path: 'a', line: 0, text: '   ' }]), '')
  const m = commentsMessage([
    { path: 'src/a.js', hunk: 1, line: 2, kind: 'add', code: 'const x = 1', text: 'usa let' },
    { path: 'src/a.js', hunk: 0, line: 0, kind: 'del', code: 'old()', text: 'no lo borres' },
    { path: 'b.py', hunk: null, line: 4, kind: 'ctx', code: 'pass', text: 'documenta' },
  ], 'Intro:')
  const l = m.split('\n')
  assert.equal(l[0], 'Intro:')
  assert.ok(m.indexOf('bloque 1, línea 1') < m.indexOf('bloque 2, línea 3'))   // ordenados dentro del archivo
  assert.match(m, /`−old\(\)`/)
  assert.match(m, /`\+const x = 1`/)
  assert.match(m, /b\.py:\n- línea 5: ` pass`\n {2}documenta/)
})

test('UX-001: CodePanel usa pestañas ARIA accesibles, separador y comentarios; sin estado vacío propio ni raíl de letras', () => {
  const cp = src('components/CodePanel.jsx')
  assert.match(cp, /role="tablist"/)
  assert.match(cp, /role="tab" id=\{`code-tab-\$\{k\}`\} aria-controls=\{`code-tp-\$\{k\}`\}/)
  assert.match(cp, /role="tabpanel"/)
  assert.match(cp, /tabindex=\{current\(\) === k \? 0 : -1\}/)
  assert.match(cp, /onKeyDown=\{\(e\) => onTabKey\(e, i\(\)\)\}/)
  assert.match(cp, /role="separator" aria-orientation="vertical"/)
  assert.doesNotMatch(cp, /code-empty/)                                      // el único estado vacío es el del centro
  assert.doesNotMatch(cp, /code-rail/)                                       // nada de letras sueltas (R T V A…): iconos en la cabecera
  assert.match(cp, /<Icon name=\{PANE_ICON\[k\]\}/)                         // cada pestaña lleva icono y nombre
  assert.match(cp, /data-testid="code-panel-title"><Icon name=\{PANE_ICON\[current\(\)\]\}/)   // el título es el del panel activo
  assert.match(cp, /panelWidthFor\(paneWidth\(\), box\(\)\)/)                 // el ancho se limita con el área de Code: no se sale
  assert.match(cp, /<ReviewPane [^>]*conv=\{activeConvId\(\)\}[^>]*onSend=\{setSendRequest\}/)          // comentarios y diffs: ReviewPane, solo de esta conversación
  assert.match(cp, /<TerminalPanel \/>/)
  assert.match(cp, /<SubagentBudget /)
  assert.match(cp, /<CodeBackground /)
  assert.match(cp, /<EnvironmentPane /)
})

test('Code como Claude Code: sin columna de sesiones; un solo botón de paneles; dock flotante cerrado; fila de carpeta · entorno · permisos · modelo', () => {
  const cv = src('components/CodeView.jsx')
  assert.doesNotMatch(cv, /CodeSessions/)                                    // las sesiones viven en la barra lateral de la app
  assert.match(cv, /if \(dock\(\)\.open\) closeDock\(\)/)                     // el dock flotante no tapa Code
  assert.ok(cv.includes('containerWidth={w}'))
  const top = src('components/TopBar.jsx')
  assert.match(top, /<Show when=\{props\.activeTab\(\) === 'code'\}><CodeHeaderTools \/><\/Show>/)
  assert.match(top, /props\.activeTab\(\) === 'code' \? \[\] : toolbarIcons/)
  assert.match(top, /code2\.new_session/)
  const ht = src('components/CodeHeaderTools.jsx')
  assert.match(ht, /onClick=\{toggleCodeDock\}/)
  assert.equal(ht.match(/<button/g).length, 1)                               // los paneles se eligen dentro, no se repiten aquí
  assert.match(src('components/ItemMenu.jsx'), /role="menu"/)
  const bar = src('components/CodeComposerBar.jsx')
  for (const x of [/<EnvironmentPicker compact/, /ariaLabel=\{t\('code\.folder'\)\}/, /data-testid="code-model"/, /ariaLabel=\{t\('code\.permission'\)\}/]) assert.match(bar, x)
  const chat = src('components/Chat.jsx')
  assert.doesNotMatch(chat, /<ComposerChips/)                                // sin chips que repiten la fila
  const sb = src('components/Sidebar.jsx')
  assert.match(sb, /code2\.sessions_empty/)
})

test('UX-001: claves ux.code.* en las seis lenguas', async () => {
  const claves = (o) => Object.keys(o).filter(k => k.startsWith('ux.code.')).sort()
  const ref = claves((await import('../src/i18n/es.js')).default)
  assert.ok(ref.length >= 30)
  for (const l of ['en', 'ca', 'fr', 'de', 'zh']) assert.deepEqual(claves((await import(`../src/i18n/${l}.js`)).default), ref, l)
})
