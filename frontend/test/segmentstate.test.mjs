import test from 'node:test'
import assert from 'node:assert/strict'
import { segmentState, ST } from '../src/services/progress.js'

const s = (status) => ({ status })
test('segmentState: hecho→hecho es un tramo completo; hecho→en vivo llega al paso activo; el resto, gris', () => {
  assert.equal(segmentState(s(ST.DONE), s(ST.DONE)), 'done')
  assert.equal(segmentState(s(ST.DONE), s(ST.RUN)), 'active')
  assert.equal(segmentState(s(ST.DONE), s(ST.WAIT)), 'active')
  assert.equal(segmentState(s(ST.DONE), s(ST.NORESP)), 'active')
  assert.equal(segmentState(s(ST.DONE), s(ST.PEND)), '')
  assert.equal(segmentState(s(ST.RUN), s(ST.PEND)), '')
  assert.equal(segmentState(s(ST.PEND), s(ST.PEND)), '')
})
test('segmentState: un paso fallido, omitido, interrumpido o cancelado corta la línea de color', () => {
  for (const x of [ST.FAIL, ST.SKIP, ST.INT, ST.CAN]) {
    assert.equal(segmentState(s(x), s(ST.DONE)), '')
    assert.equal(segmentState(s(ST.DONE), s(x)), '')
  }
})
test('segmentState: sin paso siguiente (el último) o sin paso → sin línea', () => {
  assert.equal(segmentState(s(ST.DONE), undefined), '')
  assert.equal(segmentState(undefined, s(ST.DONE)), '')
})
