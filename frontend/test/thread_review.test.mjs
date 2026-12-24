import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { FLOW, boardColumns, flowKey, createBody } from '../src/services/threads.js'
import { sortFindings, turnTitle } from '../src/services/review.js'

const src = (p) => readFileSync(new URL(`../src/${p}`, import.meta.url), 'utf8')

test('tablero: cada hilo en su columna y dos hilos no se mezclan', () => {
  const a = { id: 'a', state: 'working', flow: 'planning' }, b = { id: 'b', state: 'review_ready', flow: 'in_review' }
  const cols = boardColumns([a, b, { id: 'c', flow: 'running', resolved: true }, { id: 'd' }])
  assert.deepEqual(Object.keys(cols), FLOW)
  assert.deepEqual(cols.planning, [a]); assert.deepEqual(cols.in_review, [b])
  assert.deepEqual(cols.done.map(t => t.id), ['c']); assert.deepEqual(cols.queued.map(t => t.id), ['d'])
})
test('el rótulo del hilo dice la fase, salvo que te necesite o haya fallado', () => {
  assert.equal(flowKey({ state: 'working', flow: 'planning' }), 'thr.flow_planning')
  assert.equal(flowKey({ state: 'blocked', flow: 'running' }), 'thr.st_blocked')
})
test('solo se pide carpeta propia si se marca', () => {
  assert.equal(createBody({ folderId: 'f', task: 'x', isolation: 'worktree' }).isolation, 'worktree')
  assert.equal('isolation' in createBody({ folderId: 'f', task: 'x', isolation: 'none' }), false)
})
test('hallazgos: abiertos y graves primero; el turno se nombra por sus archivos', () => {
  const f = (id, severity, state) => ({ id, severity, state })
  assert.deepEqual(sortFindings([f(1, 'high', 'fixed'), f(2, 'low', 'open'), f(3, 'high', 'open')]).map(x => x.id), [3, 2, 1])
  assert.equal(turnTitle(['a/calc.py', 'nota.md', 'x.js']), 'calc.py, nota.md +1')
})
test('«Revisión» vive en Andromeda Code: en su panel y dentro de cada hilo, nunca en el chat', () => {
  const users = readdirSync(new URL('../src/components', import.meta.url)).filter(n => n.endsWith('.jsx') && /import\s+ReviewPane|import\('\.\/ReviewPane|import\s+CodePanel|import\('\.\/CodePanel|ThreadReview\.jsx'/.test(src(`components/${n}`)))
  assert.deepEqual(users.sort(), ['CodePanel.jsx', 'CodeView.jsx', 'ThreadReview.jsx', 'ThreadView.jsx'])
})
test('los textos nuevos están en los seis idiomas', async () => {
  const dict = {}
  for (const l of ['es', 'en', 'ca', 'de', 'fr', 'zh']) dict[l] = (await import(`../src/i18n/pmn/${l}.js`)).default
  const keys = Object.keys(dict.es).filter(k => /^(thr|pmn\.rev_)/.test(k))
  for (const l in dict) for (const k of keys) assert.ok(dict[l][k], `${l}: ${k}`)
})
