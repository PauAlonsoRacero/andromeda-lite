import test from 'node:test'
import assert from 'node:assert/strict'
import { describe, normalize, fetchModelState, STATES } from '../src/services/modelState.js'

test('cada estado tiene punto y claves i18n propias', () => {
  const dots = STATES.map(s => describe({ state: s, cause: 'ok', action: 'none' }).dot)
  assert.deepEqual(dots, ['red', 'amber', 'green', 'amber', 'red'])
  assert.equal(describe({ state: 'degraded', cause: 'partial_gpu', action: 'smaller_model' }).causeKey, 'modelstate.cause_partial_gpu')
  assert.equal(describe({ state: 'ready', cause: 'ok', action: 'none' }).actionKey, '')
})
test('datos raros se normalizan a «ausente» sin lanzar', () => {
  assert.equal(normalize(null).state, 'absent')
  assert.equal(normalize({ state: 'inventado' }).state, 'absent')
  assert.equal(describe(undefined).actionKey, 'modelstate.action_start_provider')
})
test('el cambio automático de modelo se explica con su razón', () => {
  const d = describe({ state: 'ready', cause: 'ok', action: 'none', switch: { from: 'a', to: 'b', reason: 'stuck' } })
  assert.equal(d.switchKey, 'modelstate.switch_stuck')
  assert.equal(d.switch.to, 'b')
})
test('proveedor caído y recuperado', async () => {
  let mode = 'down'
  globalThis.fetch = async () => {
    if (mode === 'down') throw new Error('ECONNREFUSED')
    if (mode === '500') return { ok: false }
    return { ok: true, json: async () => ({ state: 'ready', cause: 'ok', action: 'none', model: 'q' }) }
  }
  assert.equal((await fetchModelState()).state, 'absent')
  mode = '500'; const e = await fetchModelState(); assert.equal(e.state, 'error'); assert.equal(e.action, 'retry')
  mode = 'up'; assert.equal((await fetchModelState('q')).state, 'ready')
})
