import test from 'node:test'
import assert from 'node:assert/strict'
import { STEPS, groupByStatus, offItems, canImport, nextStep, prevStep, applyBody, statusKey, kindKey } from '../src/services/importflow.js'

const items = [
  { id: 'a', kind: 'skill', status: 'safe' }, { id: 'b', kind: 'hook', status: 'disabled' },
  { id: 'c', kind: 'skill', status: 'quarantine' }, { id: 'd', kind: 'instructions', status: 'omitted' }, { id: 'e', kind: 'x', status: 'raro' },
]
test('agrupa por estado y lo desconocido va a omitido', () => {
  const g = groupByStatus(items)
  assert.deepEqual(Object.keys(g), ['safe', 'disabled', 'quarantine', 'omitted'])
  assert.equal(g.safe.length, 1); assert.equal(g.omitted.length, 2)
  assert.deepEqual(groupByStatus(null).safe, [])
})
test('lo que queda fuera de lo activo se calcula siempre', () => {
  assert.deepEqual(offItems(items).map((i) => i.id), ['b', 'c', 'd', 'e'])
})
test('solo se puede importar si hay algo seguro o apagado que copiar', () => {
  assert.equal(canImport({ counts: { safe: 0, disabled: 0, quarantine: 3, omitted: 2 } }), false)
  assert.equal(canImport({ counts: { safe: 0, disabled: 1 } }), true)
  assert.equal(canImport(null), false)
})
test('los pasos se pueden recorrer hacia delante y hacia atrás sin salirse', () => {
  assert.equal(nextStep('origin'), 'review'); assert.equal(nextStep('done'), 'done')
  assert.equal(prevStep('review'), 'origin'); assert.equal(prevStep('origin'), 'origin')
  assert.deepEqual(STEPS, ['origin', 'review', 'confirm', 'done'])
})
test('el cuerpo de importar lleva huella y confirmación; ZIP o carpeta, nunca los dos', () => {
  assert.deepEqual(applyBody({ path: '/x' }, { fingerprint: 'f' }, false), { path: '/x', fingerprint: 'f', confirm: true, activate: false })
  const z = applyBody({ zipId: 'abc', path: '/x' }, { fingerprint: 'f' }, true)
  assert.equal(z.zip_id, 'abc'); assert.equal('path' in z, false); assert.equal(z.activate, true)
})
test('claves de texto', () => {
  assert.equal(statusKey('safe'), 'imp.st_safe'); assert.equal(statusKey('zzz'), 'imp.st_omitted')
  assert.equal(kindKey('mcp'), 'imp.k_mcp'); assert.equal(kindKey('nada'), 'imp.k_other')
})
