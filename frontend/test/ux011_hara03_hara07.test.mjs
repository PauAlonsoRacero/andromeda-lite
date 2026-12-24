// UX-011 (registro de tipos y Hoja), HAR-A03 (segundo plano en Code) y HAR-A07 (presupuesto de subagentes): lógica pura.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { ARTIFACT_TYPES, LAYOUTS, artifactType, layoutOf, formatsOf, askPrompt } from '../src/artifacts/registry.js'
import { colName, cellRef, opCelda, mostrar, esError } from '../src/artifacts/sheet/sheetgrid.js'
import { ordenar, estado, siguiente, listUrl, tailUrl, duracion, sinAnsi, POLL_MS, IDLE_MS } from '../src/services/bgprocs.js'
import { resumen, kTok } from '../src/services/subbudget.js'
import { emptyRun, applyEvents } from '../src/services/agentRun.js'

test('UX-011: el registro tiene F1 (docs, slides, sheet), F2 (data) y F3 (design, whiteboard), cada uno con layout válido', () => {
  const ids = ARTIFACT_TYPES.map(t => t.id)
  assert.deepEqual(ids, ['docs', 'slides', 'sheet', 'data', 'design', 'whiteboard', 'page'])
  for (const t of ARTIFACT_TYPES) {
    assert.ok(LAYOUTS.includes(t.layout), t.id)
    assert.equal(typeof t.load, 'function')
    assert.ok(t.formats.length && t.templates.length && t.labelKey.startsWith('studio.type_'))
    assert.equal(t.route, `artifacts/${t.id}`)
  }
  assert.deepEqual(ARTIFACT_TYPES.filter(t => t.phase === 'F1').map(t => t.id), ['docs', 'slides', 'sheet'])
  assert.equal(artifactType('whiteboard').beta, true)
})

test('UX-011: layouts del maestro (editor completo vs chat a la izquierda) y tipo desconocido', () => {
  assert.equal(layoutOf('docs'), 'editor'); assert.equal(layoutOf('sheet'), 'editor'); assert.equal(layoutOf('whiteboard'), 'editor')
  assert.equal(layoutOf('slides'), 'split'); assert.equal(layoutOf('design'), 'split'); assert.equal(layoutOf('data'), 'split')
  assert.equal(artifactType('video'), null); assert.deepEqual(formatsOf('video'), [])
  assert.deepEqual(formatsOf('sheet'), ['xlsx', 'csv', 'json'])
})

test('UX-011: «Preguntar al modelo» lleva id y tipo del artefacto', () => {
  const p = askPrompt('En «{title}» (id {id}, tipo {type}): {ask}', { id: 'a1', type: 'sheet', title: 'Gastos' }, '  suma la columna B ')
  assert.equal(p, 'En «Gastos» (id a1, tipo sheet): suma la columna B')
})

test('UX-011 Hoja: referencias, parche de celda y valores mostrados', () => {
  assert.equal(colName(0), 'A'); assert.equal(cellRef(4, 1), 'B5')
  assert.deepEqual(opCelda(0, 0, '42'), { op: 'cell_set', ref: 'A1', value: 42 })
  assert.deepEqual(opCelda(0, 1, '=SUM(A1:A3)'), { op: 'cell_set', ref: 'B1', value: '=SUM(A1:A3)' })
  assert.deepEqual(opCelda(1, 0, 'texto'), { op: 'cell_set', ref: 'A2', value: 'texto' })
  assert.equal(mostrar([[1 / 3]], 0, 0), '0.333333'); assert.equal(mostrar([], 3, 3), '')
  assert.ok(esError('#DIV/0!') && esError('#REF!') && !esError('#hashtag') && !esError(5))
})

test('HAR-A03: orden, estado, intervalos, URLs y salida sin ANSI', () => {
  const l = ordenar([{ id: 'a', alive: false, started: 9 }, { id: 'b', alive: true, started: 1 }, { id: 'c', alive: true, started: 5 }])
  assert.deepEqual(l.map(p => p.id), ['c', 'b', 'a'])
  assert.equal(estado({ alive: true }), 'running'); assert.equal(estado({ alive: false, exit_code: 0 }), 'exited'); assert.equal(estado({ alive: false, exit_code: 1 }), 'failed')
  assert.equal(siguiente(l), POLL_MS); assert.equal(siguiente([{ alive: false }]), IDLE_MS); assert.equal(siguiente([]), IDLE_MS)
  assert.equal(listUrl('f 1'), '/api/code/background?folder=f%201'); assert.equal(listUrl(null), '/api/code/background')
  assert.match(tailUrl('x/y'), /^\/api\/code\/background\/x%2Fy\?chars=\d+$/)
  assert.equal(duracion(100, 165_000), '1 min 05 s'); assert.equal(duracion(100, 100_000), '0 s')
  assert.equal(sinAnsi('\x1b[32mok\x1b[0m\r\nfin\rx'), 'ok\r\nfin\nx')
})

test('HAR-A07: el reductor guarda el presupuesto agregado y la barra avisa al 80 %', () => {
  let r = applyEvents(emptyRun(), [{ type: 'subagent_start', name: 'editor' },
    { type: 'subagent_done', name: 'editor', ok: true, ms: 10, tokens: 900, budget_used: 2, budget_max: 3, budget_tokens: 8200, budget_max_tokens: 10000 }])
  assert.deepEqual(r.subBudget, { used: 2, max: 3, tokens: 8200, maxTokens: 10000 })
  const s = resumen(r.subBudget)
  assert.equal(s.calls.level, 'ok'); assert.equal(s.calls.pct, 67); assert.equal(s.tokens.level, 'warn')
  assert.equal(resumen({ used: 3, max: 3, tokens: 10, maxTokens: null }).calls.level, 'full')
  assert.equal(resumen({ used: 1, max: 3, tokens: 10, maxTokens: null }).tokens, null)
  assert.equal(resumen(null), null)
  r = applyEvents(emptyRun(), [{ type: 'subagent_done', name: 'x', ok: true, tokens: 1 }])   // eventos antiguos sin presupuesto
  assert.equal(r.subBudget, null)
  assert.equal(kTok(12345), '12.3 k'); assert.equal(kTok(2000), '2 k'); assert.equal(kTok(15), '15')
})
