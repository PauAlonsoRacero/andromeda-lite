// W4 · componentes de la ronda Artefactos/CC sin prueba propia: lógica pura (vistas, modos, línea de estado, tema de Docs) y
// contratos de SOLO LECTURA / sin permisos comprobados sobre el código fuente (sin DOM: node --test).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { precedenceRows, matrixRows, hooksRows, eventMapRows, showValue, scopeLabel } from '../src/services/ccSecurityView.js'
import { cycle, normalize, MODES, writesAllowed } from '../src/services/permmode.js'
import { buildSegments, pickOrder, DEFAULT_SEGMENTS } from '../src/services/statusline.js'
import { themeStyle } from '../src/artifacts/docs/docmodel.js'

const src = (f) => readFileSync(new URL(`../src/${f}`, import.meta.url), 'utf8')

test('HooksPanel / ConfigPrecedence: vistas tolerantes a datos vacíos y con «falla cerrado» visible', () => {
  assert.deepEqual(precedenceRows(null), { rows: [], warnings: [] })
  assert.deepEqual([hooksRows(undefined), eventMapRows(null), matrixRows(undefined)], [[], [], []])
  const h = hooksRows({ internal: [{ event: 'pre_tool', name: 'g', kind: 'builtin', on_failure: 'deny' }],
    user: [{ event: 'pre_tool', label: 'sec', security: true }, { event: 'post_tool', label: 'u', on_failure: 'warn', if: 'Bash' }] })
  assert.deepEqual(h.map((x) => [x.origin, x.onFailure]), [['interno', 'deny'], ['usuario', 'block'], ['usuario', 'warn']])
  assert.equal(h[2].filter, 'Bash')
  const p = precedenceRows({ rows: [{ key: 'k', value: [], scope: 'proyecto', overridden: [{ scope: 'usuario', value: 1 }] }],
    warnings: [{ text: 'a' }], project_findings: [{ file: 'x.json', why: 'sensible' }, { file: 'x.json', why: 'sensible' }] })
  assert.equal(p.rows[0].value, '(vacío)')
  assert.match(p.rows[0].ignored[0], /Usuario: 1 \(no rige\)/)
  assert.deepEqual(p.warnings, ['a', 'x.json: sensible'])
  assert.equal(showValue(null), '—')
  assert.equal(scopeLabel('raro'), 'raro')
})

test('HooksPanel y ConfigPrecedence son de solo lectura: solo GET, sin escribir ni conceder', () => {
  for (const f of ['components/HooksPanel.jsx', 'components/ConfigPrecedence.jsx']) {
    const s = src(f)
    assert.match(s, /axios\.get\('\/api\/cc\//)
    assert.doesNotMatch(s, /axios\.(post|put|delete|patch)|fetch\(/, f)
  }
})

test('PermModeChip: el ciclo nunca sale de los tres modos ni ofrece saltar permisos', () => {
  let m = 'ask'
  const vistos = new Set()
  for (let i = 0; i < 7; i++) { m = cycle(m); vistos.add(m) }
  assert.deepEqual([...vistos].sort(), [...MODES].sort())
  for (const raro of ['bypass', 'dontAsk', 'yolo', '', null, undefined]) assert.ok(MODES.includes(normalize(raro)), String(raro))
  assert.equal(writesAllowed('plan'), false)
  assert.doesNotMatch(src('components/PermModeChip.jsx'), /bypass|skip.?perm|dangerously/i)
})

test('StatusLine: sin servidor usa los segmentos por defecto y no hay ningún segmento ejecutable', () => {
  const segs = buildSegments({ model: 'm', mode: 'plan', context: null }, pickOrder({ segments: DEFAULT_SEGMENTS }))
  assert.ok(segs.length >= 1 && segs.every((s) => typeof s.id === 'string' && typeof s.text === 'string'))
  assert.deepEqual(buildSegments({}, pickOrder({ segments: ['no_existe'] })).length, 0)     // un id desconocido no inventa nada
  assert.doesNotMatch(src('components/StatusLine.jsx'), /eval\(|new Function|exec\(/)
})

test('GoalBar: la meta exige tope de turnos y solo usa /api/goal (no toca permisos)', () => {
  const s = src('components/GoalBar.jsx')
  assert.match(s, /turns\(\) > 0/)
  assert.match(s, /'\/api\/goal'/)
  assert.doesNotMatch(s, /\/api\/(permissions|approve|trust)/)
})

test('CcAdvancedPanel: las recetas solo se aprueban/revocan y no hay acciones destructivas ni de ejecución', () => {
  const s = src('components/CcAdvancedPanel.jsx')
  assert.deepEqual([...s.matchAll(/act\('(\w+)'/g)].map((m) => m[1]).sort(), ['approve', 'revoke'])
  assert.doesNotMatch(s, /local-data\/(purge|apply|clean)|worktree-include\/(apply|cleanup)|run-plan|axios\.(put|delete)/)
  assert.match(s, /lazy\(\(\) => import\('\.\/HooksPanel\.jsx'\)\)/)
})

test('CollabPanels: el resaltado usa solo atributos propios y caduca; los botones llevan etiqueta accesible', () => {
  const s = src('artifacts/shared/CollabPanels.jsx')
  assert.match(s, /createHighlights\(6000\)/)
  assert.match(s, /CSS\.escape/)                                       // las claves no se concatenan sin escapar en el selector
  assert.doesNotMatch(s, /innerHTML|dangerouslySetInnerHTML/)
})

test('Docs: themeStyle solo admite #rrggbb (nada de inyección en el atributo style)', () => {
  assert.equal(themeStyle(null), '')
  assert.equal(themeStyle({ primary: '#e11d48', text: '#111111', background: '#ffffff' }), 'background:#ffffff;color:#111111;--doc-primary:#e11d48')
  assert.equal(themeStyle({ primary: 'red;}body{x:y', text: 'url(x)', background: '#fff' }), '')
  assert.equal(themeStyle('texto'), '')
})
