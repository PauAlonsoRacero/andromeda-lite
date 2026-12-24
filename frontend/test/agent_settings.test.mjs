// E17/E18: lo que enseña el panel «Agentes» de Code. Aprobar tiene que decir qué se aprueba y mandar la huella de ESE archivo.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { ROLES, approvals, roleOptions } from '../src/services/agentSettings.js'
import { PANEL_TABS, PANE_ICON } from '../src/services/codeLayout.js'
import { codeJobOptions } from '../src/widgets/codeMode.js'

const es = (await import('../src/i18n/pmn/es.js')).default
const tx = (k) => es[k] ?? assert.fail(`falta ${k}`)

test('un papel ofrece los modelos instalados y conserva el que ya no está', () => {
  const o = roleOptions({ available: ['a', 'b'], models: { plan: 'quitado' } }, 'plan', 'igual')
  assert.deepEqual(o.map(x => x.id), ['', 'a', 'b', 'quitado'])
  assert.deepEqual(roleOptions(null, 'plan', 'igual'), [{ id: '', label: 'igual' }])
})

test('lo pendiente dice qué pide y lleva su huella', () => {
  const team = { agents: [{ name: 'x', state: 'active' }, { name: 'pinta', state: 'pending', sha256: 's1', reasons: ['writes', 'tool:run_command', 'model:strong'], changed: true }] }
  const layers = { pending: [{ file: 'settings.json', sha256: 's2', keys: ['permissions.allow'], values: { 'permissions.allow': ['run_command(npm test)'] } }] }
  const [a, b] = approvals(team, layers, tx)
  assert.equal(a.detail, 'trabaja en una copia, usa run_command, pide el modelo potente')
  assert.deepEqual([a.url, a.body.sha256, a.changed], ['/agents/pinta/approve', 's1', true])
  assert.deepEqual([b.url, b.body], ['/settings/approve', { file: 'settings.json', sha256: 's2' }])
  assert.match(b.detail, /run_command\(npm test\)/)
  assert.deepEqual(approvals(undefined, undefined, tx), [])
})

test('el panel está en Code y el modo automático llega al servidor', () => {
  assert.ok(PANEL_TABS.includes('agents') && PANE_ICON.agents)
  for (const r of ROLES) tx(`pmn.ag_${r}`)
  assert.equal(codeJobOptions({ on: true, folderId: 'f', permission: 'auto' }).permission_mode, 'auto')
})

test('el visto bueno a un cambio grande no se presenta como una herramienta', () => {
  const s = readFileSync(new URL('../src/components/ApprovalCard.jsx', import.meta.url), 'utf8')
  assert.match(s, /plan\(\) \? tp\('pmn\.gate_title'\)/)
})
