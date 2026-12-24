// PMN-017/018 — caracterización: el atajo en línea que había en App.jsx (copiado tal cual, 5-dic) frente al registro.
// Para el uso previsto (Primary exacto) el resultado observable es el mismo. Las diferencias intencionadas están listadas abajo.
import test from 'node:test'
import assert from 'node:assert/strict'
import { createDefaultRegistry } from '../src/services/commands.js'

// Copia literal de la cadena if/else de App.jsx antes del cambio
function legacy(e, st) {
  const isEmergencyKey = (e) => !!((e.ctrlKey || e.metaKey) && e.shiftKey && !e.altKey && (e.key === '.' || e.key === '>' || e.code === 'Period'))
  if (isEmergencyKey(e)) return 'emergency'
  else if (e.key === 'Escape' && st.settingsOpen && !st.settingsClosing) return 'close'
  else if ((e.ctrlKey || e.metaKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'k') return 'palette'
  else if ((e.ctrlKey || e.metaKey) && e.key === ',') return 'settings'
  return null
}
const MAP = { 'app.emergency.stop': 'emergency', 'app.settings.close': 'close', 'app.palette.toggle': 'palette', 'app.settings.toggle': 'settings' }
function modern(platform, e, st) {
  const r = createDefaultRegistry({ platform }); let out = null
  r.bindHandlers(Object.fromEntries(Object.keys(MAP).map(id => [id, () => { out = MAP[id] }])))
  r.handleKey({ preventDefault() {}, ...e }, st)
  return out
}

const KEYS = [{ key: 'k' }, { key: 'K' }, { key: ',' }, { key: '.' }, { key: '>' }, { key: ':', code: 'Period' }, { key: 'Escape' }, { key: 'a' }, { key: 'Enter' }]
const STATES = [{ settingsOpen: false, settingsClosing: false }, { settingsOpen: true, settingsClosing: false }, { settingsOpen: true, settingsClosing: true }]

for (const [platform, primary] of [['windows', 'ctrlKey'], ['linux', 'ctrlKey'], ['mac', 'metaKey']]) {
  test(`caracterización ${platform}: mismo resultado que el listener previo con Primary exacto`, () => {
    let compared = 0
    for (const k of KEYS) for (const shift of [false, true]) for (const withPrimary of [false, true]) for (const st of STATES) {
      if (k.key === ',' && shift) continue                 // diferencia intencionada (abajo): antes aceptaba Mayús
      if (k.key === 'Escape' && (shift || withPrimary)) continue   // idem para Esc con modificadores
      const e = { ...k, ctrlKey: false, metaKey: false, altKey: false, shiftKey: shift, [primary]: withPrimary }
      assert.equal(modern(platform, e, st), legacy(e, st), JSON.stringify({ e, st }))
      compared++
    }
    assert.ok(compared > 60)
  })
}

test('diferencias INTENCIONADAS respecto al listener previo (PMN-018)', () => {
  const st = { settingsOpen: true }
  // 1) «ctrl || meta» indiscriminado: la tecla del otro SO ya no cuenta
  assert.equal(legacy({ key: 'k', ctrlKey: true }, st), 'palette'); assert.equal(modern('mac', { key: 'k', ctrlKey: true }, st), null)
  assert.equal(legacy({ key: 'k', metaKey: true }, st), 'palette'); assert.equal(modern('windows', { key: 'k', metaKey: true }, st), null)
  // 2) Ctrl+Alt (AltGr en Windows) y composición IME nunca disparan
  assert.equal(modern('windows', { key: 'k', ctrlKey: true, altKey: true }, st), null)
  assert.equal(modern('windows', { key: 'k', ctrlKey: true, isComposing: true }, st), null)
  // 3) Primary+, y Esc exigen modificadores exactos
  assert.equal(legacy({ key: ',', ctrlKey: true, shiftKey: true }, st), 'settings'); assert.equal(modern('windows', { key: ',', ctrlKey: true, shiftKey: true }, st), null)
  assert.equal(legacy({ key: 'Escape', shiftKey: true }, st), 'close'); assert.equal(modern('windows', { key: 'Escape', shiftKey: true }, st), null)
  // 4) una tecla mantenida actúa una sola vez
  const r = createDefaultRegistry({ platform: 'windows' }); let n = 0
  r.bindHandlers({ 'app.palette.toggle': () => n++ })
  for (let i = 0; i < 5; i++) r.handleKey({ key: 'k', ctrlKey: true, repeat: i > 0, preventDefault() {} })
  assert.equal(n, 1)
})
