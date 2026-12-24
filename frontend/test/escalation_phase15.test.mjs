import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { acceptEscalation, FORCE_MODEL } from '../src/services/escalation.js'
import { applyEvents, emptyRun } from '../src/services/agentRun.js'

test('el nombre del evento coincide con el de la paleta', () => {
  assert.ok(fs.readFileSync(new URL('../src/components/CommandPalette.jsx', import.meta.url), 'utf8').includes(`FORCE_MODEL_EVENT = '${FORCE_MODEL}'`))
})
test('aceptar descarga el modelo anterior y fuerza el siguiente', async () => {
  const calls = [], ev = []
  const ok = await acceptEscalation({ from_model: 'a', to_model: 'b' }, (n, m) => ev.push([n, m]), async (u, o) => calls.push([u, JSON.parse(o.body)]))
  assert.equal(ok, true); assert.deepEqual(calls, [['/api/models/unload', { models: ['a'] }]]); assert.deepEqual(ev, [[FORCE_MODEL, 'b']])
})
test('si la descarga falla igualmente cambia de modelo; sin destino no hace nada', async () => {
  const ev = []
  assert.equal(await acceptEscalation({ from_model: 'a', to_model: 'b' }, (n, m) => ev.push(m), async () => { throw new Error('x') }), true)
  assert.deepEqual(ev, ['b'])
  assert.equal(await acceptEscalation({}, () => assert.fail('no debe emitir')), false)
})
test('el evento llega al estado del agente', () => {
  const r = applyEvents(emptyRun(), [{ type: 'escalation_suggested', from_model: 'a', to_model: 'b', from_level: 'mid', to_level: 'high', reason: 'stuck' }], 1)
  assert.equal(r.escalation.to_model, 'b'); assert.equal(r.escalation.reason, 'stuck')
})
