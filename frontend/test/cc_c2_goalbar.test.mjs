// CC-13 · textos de GoalBar/consola/modos: sin claves huérfanas ni diferencias entre idiomas; el componente usa solo claves existentes.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const src = readFileSync(new URL('../src/services/cc2Text.js', import.meta.url), 'utf8')
const keys = (lang) => {
  const m = src.match(new RegExp(`\\n  ${lang}: \\{([\\s\\S]*?)\\n  \\},`))
  return [...m[1].matchAll(/'([a-z_.]+)':/g)].map((x) => x[1])
}

test('es y en tienen las mismas claves y sin duplicados', () => {
  const es = keys('es'), en = keys('en')
  assert.equal(new Set(es).size, es.length)
  assert.deepEqual([...es].sort(), [...en].sort())
})

test('GoalBar solo usa claves definidas', () => {
  const jsx = readFileSync(new URL('../src/components/GoalBar.jsx', import.meta.url), 'utf8')
  const es = new Set(keys('es'))
  for (const m of jsx.matchAll(/ct\('([a-z_.]+?)'/g)) if (!m[1].endsWith('_')) assert.ok(es.has(m[1]), m[1])
  for (const s of ['active', 'achieved', 'impossible', 'exhausted', 'stalled', 'cancelled']) assert.ok(es.has('goal.s_' + s), s)
})

test('TasksPanel: claves ct existentes y los seis estados de la vista de agentes', () => {
  const jsx = readFileSync(new URL('../src/components/TasksPanel.jsx', import.meta.url), 'utf8')
  const es = new Set(keys('es'))
  for (const m of jsx.matchAll(/ct\('([a-z_.]+?)'/g)) if (!m[1].endsWith('_')) assert.ok(es.has(m[1]), m[1])
  for (const s of ['working', 'needs_input', 'idle', 'completed', 'failed', 'stopped']) assert.ok(es.has('con.s_' + s), s)
})
