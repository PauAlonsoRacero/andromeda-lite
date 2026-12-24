import test from 'node:test'
import assert from 'node:assert/strict'
import { diffLines, trialKey, logLine, shouldStep, approveBody } from '../src/services/skilllearning.js'

test('NEW-01/20: el diff se pinta por tipo de línea', () => {
  const d = diffLines('--- actual\n+++ propuesta\n@@ -1 +1 @@\n-viejo\n+nuevo\n igual\n')
  assert.deepEqual(d.map((x) => x.kind), ['hdr', 'hdr', 'hdr', 'del', 'add', 'ctx'])
  assert.deepEqual(diffLines(''), [])
})
test('NEW-26: estado de prueba siempre con clave conocida', () => {
  assert.equal(trialKey('ready'), 'learn.st_ready')
  assert.equal(trialKey('raro'), 'learn.st_trial')
})
test('NEW-63: el registro dice qué lee, qué patrón ve y qué propone', () => {
  assert.deepEqual(logLine({ kind: 'reading', title: 'Chat 1', conv: 'c1', runs: 2, usable: 1 }), ['learn.log_reading', 'Chat 1 (1/2)'])
  assert.deepEqual(logLine({ kind: 'pattern', pattern: ['read_file', 'create_document'], support: 3 }), ['learn.log_pattern', 'read_file → create_document ×3'])
  assert.deepEqual(logLine({ kind: 'steer', excluded: ['c2'], focus: 'ventas' }), ['learn.log_steer', 'c2, ventas'])
})
test('NEW-63: parar corta los pasos; aprobar es siempre explícito', () => {
  assert.equal(shouldStep({ state: 'running' }, false), true)
  assert.equal(shouldStep({ state: 'running' }, true), false)
  assert.equal(shouldStep({ state: 'done' }, false), false)
  assert.deepEqual(approveBody(false), { approved: true })
  assert.deepEqual(approveBody(true), { approved: true, capability_ack: true })
})
