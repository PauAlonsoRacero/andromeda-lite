import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { summarize, sectionState, nextStep, groupRuns, fmtSize, SECTIONS, RUN_GROUPS } from '../src/services/projectview.js'

const src = readFileSync(new URL('../src/components/ProjectsPanel.jsx', import.meta.url), 'utf8')

test('summarize: proyecto vacío o inexistente no rompe y no inventa datos', () => {
  for (const p of [null, undefined, {}]) {
    const s = summarize(p)
    assert.deepEqual([s.conversations, s.files, s.bytes, s.hasInstructions, s.hasMemory, s.scheduled], [0, 0, 0, false, false, false])
  }
})

test('summarize: cuenta conversaciones, archivos y bytes; instrucciones en blanco no cuentan', () => {
  const s = summarize({ conversationIds: ['a', 'b'], instructions: '   ', memory: 'x', schedule: { enabled: true } },
    { files: [{ size: 10 }, { size: 20 }], runs: [{ status: 'running' }, { status: 'error' }, { status: 'done' }] })
  assert.equal(s.conversations, 2); assert.equal(s.files, 2); assert.equal(s.bytes, 30)
  assert.equal(s.hasInstructions, false); assert.equal(s.hasMemory, true); assert.equal(s.scheduled, true)
  assert.equal(s.runsActive, 1); assert.equal(s.needsAttention, 1)
})

test('summarize: la memoria del servidor manda sobre la antigua del navegador', () => {
  assert.equal(summarize({ memory: 'vieja' }, { memory: '' }).hasMemory, false)
  assert.equal(summarize({ memory: '' }, { memory: 'nueva' }).hasMemory, true)
})

test('sectionState: vacío útil frente a relleno, para las cuatro secciones', () => {
  const vacio = summarize({})
  assert.deepEqual(SECTIONS.map(k => sectionState(k, vacio).state), ['empty', 'empty', 'empty', 'off'])
  const lleno = summarize({ instructions: 'x', memory: 'y', schedule: { enabled: true } }, { files: [{ size: 1 }] })
  assert.deepEqual(SECTIONS.map(k => sectionState(k, lleno).state), ['set', 'set', 'set', 'set'])
  assert.equal(sectionState('ctx', lleno).count, 1)
})

test('nextStep: primero instrucciones, luego archivos, luego nada', () => {
  assert.equal(nextStep(summarize({})), 'instr')
  assert.equal(nextStep(summarize({ instructions: 'x' })), 'ctx')
  assert.equal(nextStep(summarize({ instructions: 'x' }, { files: [{ size: 1 }] })), null)
})

test('groupRuns: respeta el orden, omite vacíos y estados desconocidos', () => {
  const g = groupRuns([{ status: 'done', id: 1 }, { status: 'needs_approval', id: 2 }, { status: '???', id: 3 }, { status: 'done', id: 4 }])
  assert.deepEqual(g.map(x => x.group), ['needs_approval', 'done'])
  assert.equal(g[1].items.length, 2)
  assert.deepEqual(groupRuns(null), [])
  assert.equal(RUN_GROUPS[0], 'needs_approval')
})

test('fmtSize', () => {
  assert.equal(fmtSize(5), '5 B'); assert.equal(fmtSize(2048), '2.0 KB'); assert.equal(fmtSize(3 * 1024 * 1024), '3.0 MB'); assert.equal(fmtSize(undefined), '0 B')
})

test('el panel usa el modelo, muestra resumen, ejecuciones y vacíos con acción', () => {
  assert.match(src, /from '\.\.\/services\/projectview\.js'/)
  for (const c of ['pj-summary', 'pj-runs', 'pj-empty-act', 'data-section=']) assert.ok(src.includes(c), c)
  assert.match(src, /\/api\/projects\/\$\{[^}]+\}\/runs/)
})

test('no se pierden datos: guardar conserva el resto del proyecto y nunca borra la memoria del servidor', () => {
  assert.match(src, /\.\.\.p,\s*\n\s*instructions: instructions\(\)/)
  assert.doesNotMatch(src, /delete\s+\/api\/projects\/\$\{openId\(\)\}['"`]/)
})

test('singular: «1 archivo» y «1 conversación» no se muestran en plural', () => {
  assert.match(src, /sum\(\)\.files === 1 \? 'pj\.n_file_one'/)
  assert.match(src, /sum\(\)\.conversations === 1 \? 'pj\.sum_conv_one'/)
  assert.match(src, /st\('ctx'\)\.count === 1 \? 'pj\.n_file_one'/)
})
