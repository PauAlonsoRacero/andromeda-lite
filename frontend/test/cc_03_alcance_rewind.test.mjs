import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { irreversibleLines, hasIrreversible, coverageKeys } from '../src/services/rewind.js'

const plan = { files: [], conflicts: [], irreversible: [
  { cp: 3, path: 'b.log', kind: 'created', tool: 'run_command' }, { cp: 3, path: 'a.txt', kind: 'modified', tool: 'run_command' },
  { cp: 4, path: 'a.txt', kind: 'modified', tool: 'run_command' }, { cp: 4, path: '', kind: 'background', tool: 'run_command' }],
  coverage: { recorded: ['write_file'], not_reversible: ['shell', 'git'], keep_checkpoints: 100 } }

test('irreversibleLines: agrupa por tipo, sin repetir', () => {
  const l = irreversibleLines(plan)
  assert.deepEqual(l.map(i => `${i.kind}:${i.path}`), ['created:b.log', 'modified:a.txt', 'background:'])
  assert.ok(hasIrreversible(plan)); assert.ok(!hasIrreversible({ files: [] })); assert.ok(!hasIrreversible(null))
})
test('coverageKeys: claves traducibles y tope de puntos', () => {
  assert.deepEqual(coverageKeys(plan), { recorded: ['write_file'], notReversible: ['pmn.rw_nr_shell', 'pmn.rw_nr_git'], keep: 100 })
  assert.deepEqual(coverageKeys({}), { recorded: [], notReversible: [], keep: null })
})
test('todas las claves pmn.rw_* existen en los 6 idiomas', () => {
  const kinds = ['created', 'modified', 'deleted', 'background', 'unscanned']
  const nr = ['shell', 'git', 'outside_folder', 'symlink', 'hardlink', 'oversize', 'manual_edit', 'background']
  const keys = ['pmn.rw_irr_badge', 'pmn.rw_irr_title', 'pmn.rw_scope_title', 'pmn.rw_scope_recorded', 'pmn.rw_scope_not', 'pmn.rw_scope_keep',
    ...kinds.map(k => 'pmn.rw_irr_' + k), ...nr.map(k => 'pmn.rw_nr_' + k)]
  for (const l of ['es', 'en', 'ca', 'de', 'fr', 'zh']) {
    const s = readFileSync(new URL(`../src/i18n/pmn/${l}.js`, import.meta.url), 'utf8')
    for (const k of keys) assert.equal(s.split(`'${k}'`).length - 1, 1, `${l}:${k}`)
  }
})
