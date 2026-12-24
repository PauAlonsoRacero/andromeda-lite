import test from 'node:test'
import assert from 'node:assert/strict'
import { codeJobOptions, diffLines, diffStat } from '../src/widgets/codeMode.js'

test('sin Code activo o sin carpeta no se añade nada', () => {
  assert.deepEqual(codeJobOptions(null), {})
  assert.deepEqual(codeJobOptions({ on: false, folderId: 'x' }), {})
  assert.deepEqual(codeJobOptions({ on: true, folderId: '' }), {})
})

test('opciones del trabajo: carpeta, perfil y permisos', () => {
  assert.deepEqual(codeJobOptions({ on: true, folderId: 'f1', permission: 'accept_edits', profile: 'refactor' }),
    { folder_id: 'f1', permission_mode: 'accept_edits', mode: 'act', enable_run_command: true, orchestrate: true, profile: 'refactor' })
  assert.deepEqual(codeJobOptions({ on: true, folderId: 'f1', permission: 'plan' }), { folder_id: 'f1', permission_mode: 'ask', mode: 'plan' })          // planificar no ejecuta
})

test('un modo de permisos desconocido cae a «preguntar», nunca a algo más permisivo', () => {
  assert.equal(codeJobOptions({ on: true, folderId: 'f', permission: 'bypass' }).permission_mode, 'ask')
  assert.equal(codeJobOptions({ on: true, folderId: 'f', permission: 'bypass' }).mode, 'act')
})

test('diff: clasificación y recuento', () => {
  const d = '--- antes\n+++ después\n@@ -1 +1,2 @@\n-a\n+b\n+c\n x\n'
  assert.deepEqual(diffLines(d).map(l => l.kind), ['file', 'file', 'hunk', 'del', 'add', 'add', 'ctx'])
  assert.deepEqual(diffStat(d), { add: 2, del: 1 })
  assert.deepEqual(diffLines(''), [])
})

import { validWorktreeName, pushHistory, historyStep, parseMcpText, pickFolder } from '../src/widgets/codeMode.js'

test('MCP del proyecto solo se pide si está activado', () => {
  assert.equal(codeJobOptions({ on: true, folderId: 'f', projectMcp: true }).project_mcp, true)
  assert.equal('project_mcp' in codeJobOptions({ on: true, folderId: 'f' }), false)
})

test('nombre de worktree', () => {
  for (const ok of ['feat-1', 'a.b_c', 'x']) assert.ok(validWorktreeName(ok), ok)
  for (const bad of ['', '-x', 'a/b', 'a b', '../x', 'x'.repeat(50), 'a..b', 'x.lock', '$(id)']) assert.ok(!validWorktreeName(bad), bad)
})

test('historial del terminal', () => {
  assert.deepEqual(pushHistory([], '  ls  '), ['ls'])
  assert.deepEqual(pushHistory(['ls'], 'ls'), ['ls'])
  assert.deepEqual(pushHistory(['a'], ''), ['a'])
  assert.equal(pushHistory(Array.from({ length: 50 }, (_, i) => String(i)), 'nuevo').length, 50)
  const h = ['a', 'b', 'c']
  assert.deepEqual(historyStep(h, -1, -1), { idx: 2, text: 'c' })
  assert.deepEqual(historyStep(h, 2, -1), { idx: 1, text: 'b' })
  assert.deepEqual(historyStep(h, 0, -1), { idx: 0, text: 'a' })
  assert.deepEqual(historyStep(h, 2, 1), { idx: -1, text: '' })
  assert.deepEqual(historyStep([], -1, -1), { idx: -1, text: '' })
})

test('editor MCP', () => {
  assert.deepEqual(parseMcpText(''), { ok: true, cfg: { servers: {} } })
  assert.equal(parseMcpText('{').ok, false)
  assert.equal(parseMcpText('[]').ok, false)
  assert.equal(parseMcpText('{"servers": []}').ok, false)
  assert.equal(parseMcpText('{"servers": {"a": {"command": ["x"]}}}').ok, true)
})

test('selector de carpeta: nativo, respaldo, cancelación y errores', async () => {
  const nativo = { pywebview: { api: { pick_folder: async () => '/Users/pau/p' } } }
  assert.deepEqual(await pickFolder(nativo), { path: '/Users/pau/p', error: '' })
  assert.deepEqual(await pickFolder({ pywebview: { api: { pick_folder: async () => null } } }), { path: null, error: '' })
  assert.deepEqual(await pickFolder({}, async () => ({ path: '/tmp/x', error: '' })), { path: '/tmp/x', error: '' })
  assert.deepEqual(await pickFolder({}, async () => ({ path: null, cancelled: true, error: '' })), { path: null, error: '' })
  assert.equal((await pickFolder({}, async () => { throw new Error('red') })).error, 'red')
  assert.deepEqual(await pickFolder({}), { path: null, error: '' })
  const roto = { pywebview: { api: { pick_folder: async () => { throw new Error('x') } } } }
  assert.equal((await pickFolder(roto, async () => ({ path: '/r', error: '' }))).path, '/r')   // el nativo falla → respaldo
})
