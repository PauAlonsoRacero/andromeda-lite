import test from 'node:test'
import assert from 'node:assert/strict'
import { stopEverything, isEmergencyKey } from '../src/services/emergency.js'

test('el atajo es Ctrl/Cmd+Mayús+. y nada más', () => {
  assert.equal(isEmergencyKey({ ctrlKey: true, shiftKey: true, altKey: false, key: '.' }), true)
  assert.equal(isEmergencyKey({ metaKey: true, shiftKey: true, key: '>', code: 'Period' }), true)
  assert.equal(isEmergencyKey({ ctrlKey: true, shiftKey: false, key: '.' }), false)
  assert.equal(isEmergencyKey({ shiftKey: true, key: '.' }), false)
})
test('devuelve los recuentos y no lanza si falla la red', async () => {
  const ok = await stopEverything(async () => ({ ok: true, json: async () => ({ ok: true, jobs_cancelled: 2, mcp_closed: 1 }) }))
  assert.deepEqual(ok, { ok: true, jobs: 2, mcp: 1 })
  const mal = await stopEverything(async () => { throw new Error('x') })
  assert.deepEqual(mal, { ok: false, jobs: 0, mcp: 0 })
})
