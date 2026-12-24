// UI-B: lógica pura de los entornos de Code (terminal, navegador, archivos, simuladores/VM) y de la carpeta de la sesión.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { previewKind, langOf, highlight, gitMarks, validName, editActions, chatRef } from '../src/services/codefiles.js'
import { histPush, histMove, canMove, localServers, frameNotice, VIEWPORTS } from '../src/services/browserview.js'
import { reconnectDelay, termTheme } from '../src/services/termprefs.js'
import { fase, extras, installStep, pollMs, splitArgs, envErrKey } from '../src/services/environments.js'

test('archivos: tipo de vista previa, lenguaje y resaltado sin HTML', () => {
  assert.equal(previewKind('a/logo.PNG'), 'image')
  assert.equal(previewKind('README.md'), 'markdown')
  assert.equal(previewKind('x.py'), 'code')
  assert.equal(previewKind('notas.txt'), 'text')
  assert.equal(langOf('a.tsx'), 'js')
  const h = highlight('const a = "x" // hola\nreturn 42', 'js')
  assert.equal(h.map(x => x.t).join(''), 'const a = "x" // hola\nreturn 42')       // no pierde ni añade texto
  assert.deepEqual(h.filter(x => x.c).map(x => [x.t, x.c]), [['const', 'k'], ['"x"', 's'], ['// hola', 'c'], ['return', 'k'], ['42', 'n']])
  assert.equal(highlight('<b>&</b>', 'none')[0].t, '<b>&</b>')
  assert.ok(highlight('def f():\n  # c\n  return "s"', 'py').some(x => x.c === 'c'))
})

test('archivos: marcas de git (y carpetas que contienen cambios), nombres y acciones', () => {
  const m = gitMarks([{ status: 'M', path: 'src/a/b.js' }, { status: '??', path: 'nuevo.txt' }, { status: 'R', path: 'x.js -> y.js' }])
  assert.equal(m['src/a/b.js'], 'M'); assert.equal(m['src/a'], 'dir'); assert.equal(m.src, 'dir')
  assert.equal(m['nuevo.txt'], '?'); assert.equal(m['y.js'], 'R')
  assert.ok(validName('a.txt') && !validName('../a') && !validName('a/b') && !validName('  '))
  assert.deepEqual(editActions({ type: 'dir' }).map(a => a.id), ['new_file', 'new_folder', 'rename', 'delete'])
  assert.deepEqual(editActions({ type: 'file', sensitive: true }).map(a => a.id), ['chat'])
  assert.equal(chatRef('a b.js'), '@"a b.js" ')
})

test('navegador: historial, servidores detectados y por qué no se pinta', () => {
  let h = { list: [], i: -1 }
  h = histPush(h, 'a'); h = histPush(h, 'b'); h = histPush(h, 'c')
  h = histMove(h, -1); assert.equal(h.list[h.i], 'b'); assert.ok(canMove(h, 1) && canMove(h, -1))
  h = histPush(h, 'd'); assert.deepEqual(h.list, ['a', 'b', 'd']); assert.ok(!canMove(h, 1))
  assert.deepEqual(localServers([{ alive: true, port: 5173, command: 'npm run dev' }, { alive: true, port: 5173 }, { alive: false, port: 3000 }, { alive: true, port: 'x' }]).map(s => s.url), ['http://localhost:5173/'])
  assert.equal(frameNotice({ allowed: true, embed: false, frame: 'external' }), 'external')
  assert.equal(frameNotice({ allowed: true, embed: true, reachable: false }), 'down')
  assert.equal(frameNotice({ allowed: true, embed: true, reachable: true, frame: 'frame_denied' }), 'frame_denied')
  assert.equal(frameNotice({ allowed: true, embed: true, reachable: true, frame: null }), null)
  assert.equal(frameNotice({ allowed: false }), null)
  assert.deepEqual(VIEWPORTS.desktop, { w: 1280, h: 800 })
})

test('terminal: reconexión con espera creciente y tema desde los tokens', () => {
  assert.deepEqual([0, 1, 2, 5].map(reconnectDelay), [500, 1000, 2000, 10000])
  assert.equal(reconnectDelay(6), null)
  const th = termTheme((k) => ({ '--bg-1': ' #111 ', '--text': '#eee' })[k])
  assert.equal(th.background, '#111'); assert.equal(th.foreground, '#eee'); assert.ok(th.cursor && th.red)
})

test('entornos: fases claras, acciones extra, paso del asistente y argumentos', () => {
  assert.equal(fase({ available: false, reason: 'need_xcode' }), 'missing')
  assert.equal(fase({ available: false, reason: 'engine_stopped' }), 'engine')
  assert.equal(fase({ available: true, state: 'starting' }), 'starting')
  const ios = { available: true, state: 'booted', can_exec: true, can_open_url: true, can_install: true }
  assert.deepEqual(extras(ios), { engine: false, exec: true, url: true, app: true, install: false, hint: '' })
  assert.equal(extras({ ...ios, state: 'stopped' }).exec, false)
  const falta = { available: false, reason: 'need_docker_or_vm', install: { pm: 'brew', pkg: 'orbstack' } }
  assert.ok(extras(falta).install)
  assert.deepEqual(installStep(falta), { kind: 'package', target: 'orbstack', pm: 'brew' })
  assert.equal(extras({ available: false, reason: 'need_xcode', install: { cmd: 'xcode-select --install' } }).hint, 'xcode-select --install')
  assert.equal(pollMs({ available: true, state: 'starting' }), 2000)
  assert.deepEqual(splitArgs(`ls -la "a b" ''`), ['ls', '-la', 'a b', ''])
  assert.equal(splitArgs('echo "abierto'), null)
  assert.equal(envErrKey('bad_url', 'url'), 'pane.br_reason_url_invalid')
  assert.equal(envErrKey('not_booted', 'exec'), 'env.e_not_booted')
  assert.equal(envErrKey('raro', 'start'), 'env.start_failed')
})
