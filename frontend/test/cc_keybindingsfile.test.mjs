import test from 'node:test'
import assert from 'node:assert/strict'
import { createDefaultRegistry } from '../src/services/commands.js'
import { applyKeybindingsFile } from '../src/services/keybindingsfile.js'

const resp = (d) => async () => ({ ok: true, json: async () => d })

test('keybindings.json remapea con Primary y el registro rechaza lo reservado, lo duplicado y la aprobación', async () => {
  const reg = createDefaultRegistry({ platform: 'mac' })
  const prof = { version: 1, kind: 'andromeda-keymap', bindings: { 'app.settings.toggle': ['Primary+;'], 'app.palette.toggle': ['Primary+Q'], 'app.emergency.stop': ['Primary+K'] } }
  const r = await applyKeybindingsFile(reg, resp({ exists: true, profile: prof, rejected: [] }))
  assert.deepEqual(reg.bindingsFor('app.settings.toggle', 'mac'), ['Primary+;'])             // se guarda portable; Primary se resuelve por SO al pulsar
  const ev = { key: ';', metaKey: true, ctrlKey: false, altKey: false, shiftKey: false, target: null }
  let ran = 0; reg.bindHandlers({ 'app.settings.toggle': () => { ran++ } })
  assert.equal(reg.handleKey(ev)?.id, 'app.settings.toggle'); assert.equal(ran, 1)            // en mac dispara ⌘;
  assert.equal(reg.handleKey({ ...ev, metaKey: false, ctrlKey: true }), null)                 // Ctrl+; no
  assert.ok(r.rejected.some((x) => x.id === 'app.palette.toggle'))                           // ⌘Q lo reserva el SO: se conserva el atajo por defecto
  assert.deepEqual(reg.bindingsFor('app.palette.toggle', 'mac'), ['Primary+k'])
  assert.ok(r.rejected.some((x) => x.id === 'app.emergency.stop' && /conflict/.test(x.reason)))
})
test('sin archivo, con error o con respuesta rara no se toca nada', async () => {
  const reg = createDefaultRegistry({ platform: 'linux' })
  assert.equal(await applyKeybindingsFile(reg, resp({ exists: false })), null)
  assert.equal(await applyKeybindingsFile(reg, async () => { throw new Error('x') }), null)
  assert.equal(await applyKeybindingsFile(reg, async () => ({ ok: false })), null)
  assert.deepEqual(reg.getProfile().bindings, {})
})
