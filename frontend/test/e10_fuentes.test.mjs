/** E10: archivos como fuente y cambios de todo el proyecto. */
import test from 'node:test'
import assert from 'node:assert/strict'
import { canGround, wholeFor, textLength, dataLength, partsLine } from '../src/artifacts/shared/sources.js'
import { resultLines } from '../src/artifacts/shared/generate.js'

const tr = (k, v) => k + (v ? JSON.stringify(v) : '')

test('«Solo con mis archivos» se ofrece con archivos y donde hay sitio para la cita', () => {
  const f = [{ name: 'a.pdf', data: 'AA', size: 3 }]
  for (const x of ['docs', 'slides', 'sheet']) assert.equal(canGround(x, f), true)
  for (const x of ['design', 'whiteboard', 'data', 'page']) assert.equal(canGround(x, f), false)
  assert.equal(canGround('docs', []), false)
})
test('texto y binarios se cuentan por separado, sin fallar si falta uno', () => {
  const f = [{ name: 'a.txt', text: 'hola' }, { name: 'b.xlsx', data: 'AAAA', size: 1200 }]
  assert.equal(textLength(f), 4)
  assert.equal(dataLength(f), 1200)
})
test('un Excel enseña sus pestañas y lo demás, cuántas partes tiene', () => {
  assert.equal(partsLine([{ ref: 'v.xlsx!Ventas' }, { ref: 'v.xlsx!Costes' }], tr), 'Ventas, Costes')
  assert.equal(partsLine([{ ref: 'a.pdf p.1' }, { ref: 'a.pdf p.2' }], tr), 'gen.src_parts{"n":2}')
})
test('los cambios de todo el proyecto solo salen donde hay texto que reescribir', () => {
  assert.deepEqual(wholeFor('slides'), ['exec', 'warm', 'lang'])
  assert.deepEqual(wholeFor('sheet'), [])
})
test('el resultado cuenta los textos, lo citado y lo quitado', () => {
  const l = resultLines({ type: 'done', changed: true, mode: 'edit', counts: { texts: 9 }, notes: [{ code: 'grounded_dropped', n: 2, detail: 'x' }] }, tr)
  assert.match(l[0], /gen\.n_texts\{"n":9\}/)
  assert.match(l[1], /note_grounded_dropped/)
  assert.equal(resultLines({ type: 'error', code: 'ungrounded' }, tr)[0], 'gen.err_ungrounded')
})
