import test from 'node:test'
import assert from 'node:assert/strict'
import { normalizeUrl, isLocalDev, reasonKey, VIEWPORTS } from '../src/services/browserview.js'
import { visibleRows, menuActions, joinPath, parentOf } from '../src/services/codefiles.js'
import { pickTerminalPrefs, TERM_DEFAULTS } from '../src/services/termprefs.js'

test('PANE-03: normalizar direcciones (solo http/https, localhost sin esquema → http)', () => {
  assert.equal(normalizeUrl('localhost:5173'), 'http://localhost:5173/')
  assert.equal(normalizeUrl('127.0.0.1:8080/a'), 'http://127.0.0.1:8080/a')
  assert.equal(normalizeUrl('example.com'), 'https://example.com/')
  for (const bad of ['', '   ', 'javascript:alert(1)', 'file:///etc/passwd', 'data:text/html,x', 'ftp://x.org', 'a'.repeat(2100)]) assert.equal(normalizeUrl(bad), null, bad)
})
test('PANE-03: solo se ofrece aprobar servidores locales con puerto; motivos desconocidos caen en url_invalid', () => {
  assert.equal(isLocalDev('http://localhost:5173/'), true); assert.equal(isLocalDev('http://localhost/'), false)
  assert.equal(isLocalDev('http://10.0.0.5:3000/'), false); assert.equal(isLocalDev('https://example.com:443/'), false)
  assert.equal(reasonKey('private_network'), 'pane.br_reason_private_network'); assert.equal(reasonKey('raro'), 'pane.br_reason_url_invalid')
  assert.equal(VIEWPORTS.fit, null); assert.ok(VIEWPORTS.mobile.w < VIEWPORTS.tablet.w)
})
test('PANE-04: filas visibles del árbol perezoso', () => {
  const lists = { '': [{ name: 'src', type: 'dir' }, { name: 'node_modules', type: 'dir', skipped: true }, { name: 'a.md', type: 'file' }], src: [{ name: 'x.py', type: 'file' }], node_modules: [{ name: 'z', type: 'dir' }] }
  assert.deepEqual(visibleRows(lists, new Set()).map(r => r.path), ['src', 'node_modules', 'a.md'])
  const open = visibleRows(lists, new Set(['src', 'node_modules']))
  assert.deepEqual(open.map(r => [r.path, r.depth]), [['src', 0], ['src/x.py', 1], ['node_modules', 0], ['a.md', 0]])   // lo omitido no se despliega
  assert.equal(joinPath('', 'a'), 'a'); assert.equal(joinPath('a/b', 'c'), 'a/b/c'); assert.equal(parentOf('a/b/c'), 'a/b'); assert.equal(parentOf('c'), '')
})
test('PANE-04: menú contextual según elemento y VS Code disponible', () => {
  assert.deepEqual(menuActions({ type: 'file' }).map(a => a.id), ['default', 'vscode', 'copy_path', 'reveal'])
  assert.deepEqual(menuActions({ type: 'file' }, { hasVscode: false }).map(a => a.id), ['default', 'copy_path', 'reveal'])
  assert.deepEqual(menuActions({ type: 'dir' }).map(a => a.id), ['copy_path', 'reveal'])
})
test('PANE-02: preferencias del terminal validadas', () => {
  assert.deepEqual(pickTerminalPrefs(null), TERM_DEFAULTS)
  assert.deepEqual(pickTerminalPrefs({ cursor: 'raro', blink: 'x', copyOnSelect: true, scrollback: 9e9 }), { cursor: 'block', blink: true, copyOnSelect: true, scrollback: 100000 })
  assert.equal(pickTerminalPrefs({ scrollback: 3 }).scrollback, 500); assert.equal(pickTerminalPrefs({ scrollback: 'abc' }).scrollback, 5000)
})
