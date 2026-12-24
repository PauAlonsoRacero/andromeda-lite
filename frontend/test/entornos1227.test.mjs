/** 1.2 · la vista previa mientras se crea y el sello de la revisión previa a guardar. */
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { reduceRun, resultLines, IDLE } from '../src/artifacts/shared/generate.js'

test('lo que se va terminando se guarda en orden y sin repetir', () => {
  const ev = (n, done) => ({ type: 'artifact.section_ready', n, done, total: 3, title: `P${n}` })
  const s = [ev(3, 1), ev(1, 2), ev(3, 3)].reduce(reduceRun, IDLE)
  assert.deepEqual(s.parts.map((p) => p.n), [1, 3])
  assert.equal(s.ready, 3)
  assert.equal(IDLE.parts.length, 0)
})

test('el sello dice cuántas páginas se han mirado y qué queda', () => {
  const tr = (k, v = {}) => `${k}:${v.n ?? ''}`
  const done = { type: 'done', changed: true, mode: 'create', counts: { slides: 12 } }
  assert.equal(resultLines({ ...done, check: { pages: 12, fixed: 2, ok: true, left: [] } }, tr)[1], 'gen.seal_ok:12 · gen.seal_fixed:2')
  assert.match(resultLines({ ...done, check: { pages: 12, fixed: 0, ok: false, left: ['texto cortado'] } }, tr)[1], /^gen\.seal_left/)
  assert.equal(resultLines({ ...done, check: { pages: 0, ok: true } }, tr).length, 1)
})
