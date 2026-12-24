import test from 'node:test'
import assert from 'node:assert/strict'
import { precedenceRows, matrixRows, hooksRows, eventMapRows, showValue, scopeLabel } from '../src/services/ccSecurityView.js'

test('precedencia: valor, ámbito, motivo y lo ignorado del proyecto', () => {
  const v = precedenceRows({
    rows: [{ key: 'sandbox.enabled', value: true, scope: 'defecto', why: 'por defecto', overridden: [{ scope: 'proyecto', value: false }] },
           { key: 'permissions.allow', value: [], scope: 'defecto', why: 'x', overridden: [] }],
    warnings: [{ text: 'sandbox.enabled=False (proyecto no puede aflojarlo)' }],
    project_findings: [{ file: '.andromeda/hooks.json', why: 'solo se lee de la carpeta de datos' }, { file: 'a', why: 'sandbox.enabled=False (proyecto no puede aflojarlo)' }],
  })
  assert.equal(v.rows[0].value, 'true'); assert.equal(v.rows[0].scope, 'Por defecto')
  assert.deepEqual(v.rows[0].ignored, ['Proyecto: false (no rige)']); assert.equal(v.rows[1].value, '(vacío)')
  assert.ok(v.warnings.some((w) => w.includes('hooks.json')) && v.warnings.length === 3)
})

test('hooks: internos y de usuario en una lista; falla cerrado visible; mapa de eventos', () => {
  const d = { internal: [{ event: 'pre_tool', name: 'no-secretos', kind: 'security', if: '', on_failure: 'deny' }],
              user: [{ event: 'pre_compact', label: 'guard', security: true, if: '', match: '*' }, { event: 'pre_tool', label: 'fmt', security: false, if: 'write_file(docs/*)', on_failure: 'warn' }],
              events: [{ claude_code: 'PreCompact', interno: 'pre_compact', usuario: 'pre_compact', estado: 'añadido' }, { claude_code: 'X', interno: null, usuario: null, estado: 'no aplica' }] }
  const r = hooksRows(d)
  assert.equal(r.length, 3); assert.equal(r[1].onFailure, 'block'); assert.equal(r[2].filter, 'write_file(docs/*)')
  assert.deepEqual(eventMapRows(d)[1], { cc: 'X', interno: '—', usuario: '—', estado: 'no aplica' })
})

test('utilidades y matriz', () => {
  assert.equal(showValue(null), '—'); assert.equal(showValue(['a', 'b']), 'a, b'); assert.equal(scopeLabel('managed'), 'Administrador')
  assert.deepEqual(matrixRows({ matrix: [{ key: 'hooks.json', managed: '—', usuario: 'fija', proyecto: 'no', sensitive: true }] })[0].sensitive, true)
  assert.deepEqual(hooksRows(null), []); assert.deepEqual(precedenceRows(null), { rows: [], warnings: [] })
})
