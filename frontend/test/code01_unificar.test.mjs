import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, existsSync } from 'node:fs'
import { TABS, normalize } from '../src/services/dock.js'
import { toolbarIcons, TOOL_ICONS } from '../src/services/uitools.js'

const rd = (p) => readFileSync(new URL('../src/' + p, import.meta.url), 'utf8')

test('una sola entrada: el panel «Ejecutar» está en el dock y no hay ruta ni componente Codex', () => {
  assert.ok(TABS.includes('run'))
  assert.ok(existsSync(new URL('../src/components/RunPanel.jsx', import.meta.url)))
  assert.ok(!existsSync(new URL('../src/components/Codex.jsx', import.meta.url)))
  for (const f of ['App.jsx', 'components/Sidebar.jsx', 'components/TopBar.jsx', 'components/CommandPalette.jsx'])
    assert.doesNotMatch(rd(f), /'codex'|Codex/, f)
  assert.match(rd('components/Dock.jsx'), /tab === 'run'/)
})

test('el nombre ajeno ya no aparece en ningún texto visible de los 6 idiomas', () => {
  for (const l of ['es', 'en', 'de', 'zh', 'fr', 'ca']) {
    const s = rd(`i18n/${l}.js`)
    assert.doesNotMatch(s, /'(nav|pal)\.[a-z_]*codex'/, l)
    assert.doesNotMatch(s.split('\n').filter(x => !/^\s*'codex\./.test(x)).join('\n'), /Codex/, l)   // las claves internas codex.* conservan el id, no el texto
    assert.match(s, /'pane\.tab_run'/, l)
  }
})

test('el panel aparece como icono solo en Code y una pestaña guardada «run» se conserva', () => {
  const icons = toolbarIcons('code', [{ id: 'terminal', title: 'a' }, { id: 'run', title: 'b' }]).map(i => i.id)
  assert.deepEqual(icons, ['terminal', 'run'])
  assert.deepEqual(toolbarIcons('chat', [{ id: 'run', title: 'b' }]), [])
  assert.ok(TOOL_ICONS.run)
  assert.equal(normalize({ tab: 'run' }).tab, 'run')
  assert.equal(normalize({ tab: 'codex' }).tab, 'terminal')     // valores antiguos o desconocidos no rompen
})

test('conserva la funcionalidad: lenguajes, instalación guiada y ejecución en el aislamiento', () => {
  const s = rd('components/RunPanel.jsx')
  for (const c of ['/api/sandbox/run', '/api/sandbox/languages']) assert.ok(s.includes(c), c)
})
