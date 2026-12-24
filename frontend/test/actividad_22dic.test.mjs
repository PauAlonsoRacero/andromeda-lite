// 22-dic: actividad en tres niveles, imágenes, títulos enteros, Hilos y Contexto, píxeles en las aprobaciones y barras laterales iguales.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { activityBlocks, blockTitle, commandOutput, imageUrl, imagesOf, phraseAt, PHRASES, sandboxName, spell, stepOk, terminalName } from '../src/services/stepActivity.js'
import { healTitle, nextTitle, titleFrom } from '../src/services/convTitle.js'
import { contextFiles, contextView, lastContext } from '../src/services/contextView.js'
import { fitTabs, PANE_ICON, PANEL_TABS } from '../src/services/codeLayout.js'

const src = (p) => readFileSync(new URL('../src/' + p, import.meta.url), 'utf8')
const cmd = (command, extra = {}) => ({ name: 'run_command', kind: 'exec', ok: true, args: { command }, ...extra })
const read = (path) => ({ name: 'read_file', kind: 'files', ok: true, args: { path } })

test('bloques: el texto del modelo titula lo que hizo después; sin texto, se juntan los pasos de la misma familia', () => {
  const b = activityBlocks([read('a.py'), read('b.py'), cmd('pytest', { say: '**Pruebo la integración:**' }), cmd('ls', { say: '**Pruebo la integración:**' }), { name: 'todo_write', kind: 'plan' }])
  assert.deepEqual(b.map(x => [x.title, x.steps.length]), [['', 2], ['Pruebo la integración', 2]])
  assert.equal(new Set(b.map(x => x.id)).size, 2)
  assert.deepEqual(activityBlocks([{ ...read('a.py'), say: 'Miro' }, cmd('ls'), { ...read('b.py'), say: 'Sigo' }]).map(x => [x.title, x.steps.length]), [['Miro', 2], ['Sigo', 1]])
  assert.equal(blockTitle('x'.repeat(161)), '')
  assert.equal(blockTitle('```js\ncode'), 'code')
})

test('terminal: se nombra lo que se ejecutó de verdad; lo desconocido es «Terminal»', () => {
  assert.equal(terminalName("python3 - <<'PY'"), 'Python')
  assert.equal(terminalName('/bin/zsh -c ls'), 'zsh')
  assert.equal(terminalName('"C:\\Program Files\\PowerShell\\pwsh.exe" -c x'), 'PowerShell')
  assert.equal(terminalName('constructor'), 'Terminal')
  assert.equal(terminalName(''), 'Terminal')
  assert.equal(sandboxName(cmd('ls', { exec: { sandbox: 'seatbelt' } })), 'Seatbelt')
  assert.equal(sandboxName(cmd('ls', { exec: { sandbox: 'none' } })), '')
})

test('comando: el código distinto de cero o el tiempo agotado no salen como correctos', () => {
  assert.deepEqual(commandOutput(cmd('x', { result: 'código de salida 3\nboom\n' })), { code: 3, text: 'boom' })
  assert.equal(stepOk(cmd('x', { result: 'código de salida 3\nboom' })), false)
  assert.equal(stepOk(cmd('x', { exec: { exit: 0, timeout: true } })), false)
  assert.equal(stepOk(cmd('x', { exec: { exit: 0 }, result: 'ok' })), true)
  assert.equal(stepOk({ name: 'read_file', ok: false }), false)
})

test('imágenes: las creadas o vistas; nada de un paso fallido ni de archivos que no son imagen', () => {
  assert.deepEqual(imagesOf(cmd('x', { images: ['a.png', 'a.png', 'b.txt'] })), ['a.png'])
  assert.deepEqual(imagesOf({ name: 'write_file', ok: true, args: { path: 'logo.svg' } }), ['logo.svg'])
  assert.deepEqual(imagesOf(cmd('x', { ok: false, images: ['a.png'] })), [])
  assert.equal(imageUrl('a b&c.png', { folderId: 'f1' }), '/api/code/folders/f1/fs/raw?path=a%20b%26c.png')
  assert.equal(imageUrl('a.png'), '/api/files/raw?path=a.png')
})

test('frase rotativa y duración', () => {
  assert.equal(phraseAt(0), 0)
  assert.equal(phraseAt(3300), 1)
  assert.equal(phraseAt(3200 * PHRASES), 0)
  assert.equal(spell(281000, 'es'), '4 min 41 s')
  assert.equal(spell(0, 'es'), '')
})

test('títulos: enteros, y el que pone el usuario no lo pisa el siguiente mensaje', () => {
  const largo = 'Quiero que arregles el panel lateral derecho de Andromeda Code y sus títulos'
  const u = (content) => [{ role: 'user', content }]
  assert.equal(titleFrom(largo), largo)
  assert.equal(titleFrom('a\n b'), 'a b')
  assert.ok(titleFrom('palabra '.repeat(40)).length <= 120)
  const viejo = { title: largo.slice(0, 42) + '…', messages: u(largo) }
  assert.equal(healTitle(viejo).title, largo)
  assert.equal(nextTitle(viejo, u(largo), 'Nuevo'), largo)
  const mio = { title: 'Mi nombre', titled: true, messages: u(largo) }
  assert.equal(nextTitle(mio, u(largo), 'Nuevo'), 'Mi nombre')
  assert.equal(healTitle({ ...viejo, titled: true }).title, viejo.title)
  assert.equal(nextTitle({ title: 'Puesto antes', messages: u(largo) }, u(largo), 'Nuevo'), 'Puesto antes')
})

test('contexto: cifras del servidor o nada; se guarda con la respuesta', () => {
  const c = { used: 2500, num_ctx: 10000, reserve: 2000, free: 5500, layers: [{ name: 'system', tokens: 1000 }, { name: 'instructions', tokens: 500 }, { name: 'history', tokens: 1000 }, { name: 'rara', tokens: 9 }] }
  assert.equal(lastContext([], null), null)
  assert.equal(lastContext([{ metadata: { agent_context: c } }, { metadata: {} }], null), c)
  assert.equal(lastContext([{ metadata: { agent_context: c } }], { used: 1, num_ctx: 2 }).num_ctx, 2)
  assert.equal(contextView(null), null)
  const v = contextView(c)
  assert.equal(v.pct, 25)
  assert.deepEqual(v.parts.map(p => [p.key, p.tokens]), [['instrucciones', 1500], ['historial', 1000]])
  const s = [read('a.py'), { name: 'edit_file', ok: true, args: { path: 'a.py' } }, read('b.py'), { name: 'edit_file', ok: false, args: { path: 'c.py' } }]
  assert.deepEqual(contextFiles([{ metadata: { agent_steps: s } }]), [{ path: 'b.py', changed: false }, { path: 'a.py', changed: true }])
  assert.match(src('components/Chat.jsx'), /agent_context: res\.context/)
})

test('lateral: Hilos y Contexto son secciones propias y no se repiten en la lista de paneles', () => {
  assert.ok(PANEL_TABS.includes('context') && PANE_ICON.context)
  const l = src('components/CodeLauncher.jsx')
  assert.match(l, /code-sec-threads/)
  assert.match(l, /code-sec-context/)
  assert.match(l, /!SECTIONS\.includes\(k\)/)
  assert.doesNotMatch(src('components/ThreadsPane.jsx'), /thr\.context/)
  assert.ok(fitTabs(['changes', 'context'], 'context', 150).shown.includes('context'))
})

test('aprobaciones: todas aparecen con el barrido de píxeles', () => {
  for (const f of ['ApprovalCard', 'Chat']) assert.match(src(`components/${f}.jsx`), /apc-host"><div[^\n]*approvalWipe\(el/)
  assert.match(src('styles/controls.css'), /\.pixel-wipe \{position:absolute;pointer-events:none/)
})

test('un permiso de una sesión nueva se trae a la vista: se vigila desde que existe el final del chat', () => {
  assert.match(src('components/Chat.jsx'), /ref=\{\(el\) => \{ endRef = el; queueMicrotask\(\(\) => vigilar\(el\.parentElement\)\) \}\}/)
})

test('las dos barras laterales comparten una sola regla de material', () => {
  const css = src('styles/code-clean.css')
  assert.match(css, /:is\(\.sidebar-slot \.sidebar-anim\.sidebar-open, \.code-dock \.code-side\) \{\s+background: var\(--side-bg\) !important/)
  assert.doesNotMatch(css, /--a2-panel/)
})

test('los textos nuevos existen en los seis idiomas', async () => {
  const keys = (await import('../src/i18n/pmn/es.js')).default
  const mine = Object.keys(keys).filter(k => /^pmn\.(act_|ctx_|thr_none|see_all)/.test(k))
  assert.ok(mine.length > 15)
  for (const l of ['en', 'ca', 'de', 'fr', 'zh']) {
    const d = (await import(`../src/i18n/pmn/${l}.js`)).default
    for (const k of mine) assert.ok(d[k], `${l}: ${k}`)
  }
})
