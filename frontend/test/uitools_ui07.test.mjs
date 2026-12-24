import test from 'node:test'
import assert from 'node:assert/strict'
import { toolbarIcons, composerChips, DOCK_SHORTCUTS, TOOL_ICONS } from '../src/services/uitools.js'

const AV = [{ id: 'terminal', title: 'a' }, { id: 'browser', title: 'b' }, { id: 'files', title: 'c' }]
test('UI-07: los iconos dependen del modo y de que la función exista', () => {
  assert.deepEqual(toolbarIcons('chat', AV), []); assert.deepEqual(toolbarIcons('both', AV), [])
  assert.deepEqual(toolbarIcons('code', AV).map(i => i.id), ['terminal', 'browser', 'files'])
  assert.deepEqual(toolbarIcons('code', [AV[1], AV[2]]).map(i => i.id), ['browser', 'files'])          // sin terminal (p. ej. Windows) no hay icono de terminal
  assert.deepEqual(toolbarIcons('code', [{ id: 'fantasma', title: 'x' }]), []); assert.deepEqual(toolbarIcons('code', null), [])
  assert.ok(Object.values(TOOL_ICONS).every(d => d.startsWith('M')))
})
test('UI-07: chips del compositor', () => {
  const c = composerChips({ isolated: true, sandboxKnown: true, folderName: 'proy', folderPath: '/a/proy', model: '', permission: 'accept' })
  assert.deepEqual(c.map(x => x.id), ['env', 'folder', 'model', 'mode'])
  assert.equal(c[0].key, 'pane.term_isolated'); assert.equal(c[2].key, 'chip.model_auto'); assert.equal(c[3].key, 'code.perm_accept')
  const d = composerChips({ isolated: false, sandboxKnown: false, folderName: '', model: 'gemma', permission: 'rara' })
  assert.deepEqual(d.map(x => x.id), ['model', 'mode']); assert.equal(d[0].text, 'gemma'); assert.equal(d[1].key, 'code.perm_ask')
})
test('UI-07: atajos documentados', () => { assert.equal(DOCK_SHORTCUTS.length, 2); assert.deepEqual(DOCK_SHORTCUTS[0][1], ['`']) })
