// PMN-017: registro único de comandos. Eventos/DOM simulados (sin macOS/Windows/IME reales).
import test from 'node:test'
import assert from 'node:assert/strict'
import { createRegistry, createDefaultRegistry, BUILTIN_COMMANDS } from '../src/services/commands.js'
import { registryActions, filterActions } from '../src/services/palette.js'
import { emptyProfile } from '../src/services/keymap.js'

const ev = (o, extra = {}) => {
  const e = { key: '', code: '', ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, repeat: false, defaultPrevented: false, prevented: 0, preventDefault() { this.prevented++ }, ...o, ...extra }
  return e
}
const el = ({ tag = 'DIV', terminal = false, modal = false, ds = null } = {}) => ({
  tagName: tag, isContentEditable: false,
  closest(sel) {
    if (sel.includes('.xterm')) return terminal ? this : null
    if (sel === '[data-keyscope]') return ds ? { getAttribute: () => ds } : null
    if (sel.includes('aria-modal')) return modal ? this : null
    return null
  },
})
const setup = (platform) => {
  const r = createDefaultRegistry({ platform })
  const calls = []
  r.bindHandlers({
    'app.palette.toggle': () => calls.push('palette'), 'app.settings.toggle': () => calls.push('settings'),
    'app.settings.close': () => calls.push('close'), 'app.emergency.stop': () => calls.push('emergency'),
  })
  return { r, calls }
}
const win = (o, extra) => ev({ ctrlKey: true, ...o }, extra)
const mac = (o, extra) => ev({ metaKey: true, ...o }, extra)

test('registro por defecto: sin duplicados en ninguna plataforma y snapshot estable', () => {
  for (const pf of ['mac', 'windows', 'linux']) assert.deepEqual(createDefaultRegistry({ platform: pf }).conflicts(), [])
  const s = createDefaultRegistry({ platform: 'mac' }).snapshot()
  assert.deepEqual(s.map(x => x.id), ['app.emergency.stop', 'app.palette.toggle', 'app.settings.close', 'app.settings.toggle'])
  const pal = s.find(x => x.id === 'app.palette.toggle')
  assert.deepEqual(pal.bindings, { mac: ['Primary+k'], windows: ['Primary+k'], linux: ['Primary+k'] })
  assert.deepEqual(createDefaultRegistry({ platform: 'mac' }).snapshot(), createDefaultRegistry({ platform: 'windows' }).snapshot())
})

test('register rechaza id inválido, duplicado, ámbito, sin título, conflicto, reservada y aprobación con tecla', () => {
  const r = createRegistry({ platform: 'windows' })
  r.register({ id: 'a.b', titleKey: 'x', bindings: ['Primary+J'] })
  assert.throws(() => r.register({ id: 'a.b', titleKey: 'x' }), /duplicado/)
  assert.throws(() => r.register({ id: 'Mal', titleKey: 'x' }), /inválido/)
  assert.throws(() => r.register({ id: 'a.c', titleKey: 'x', scope: 'nope' }), /ámbito/)
  assert.throws(() => r.register({ id: 'a.d' }), /titleKey/)
  assert.throws(() => r.register({ id: 'a.e', titleKey: 'x', bindings: ['Ctrl+J'] }), /conflicto/)
  assert.equal(r.get('a.e'), null)                                         // el conflictivo no queda registrado
  assert.throws(() => r.register({ id: 'a.f', titleKey: 'x', bindings: ['Alt+F4'] }), /reserved-os/)
  assert.throws(() => r.register({ id: 'a.g', titleKey: 'x', bindings: ['Primary+C'] }), /reserved-edit/)
  assert.throws(() => r.register({ id: 'a.h', titleKey: 'x', bindings: ['j'] }), /bare-printable/)
  assert.throws(() => r.register({ id: 'approval.accept', titleKey: 'x', kind: 'approval', bindings: ['Enter'] }), /aprobaci/)
  r.register({ id: 'approval.accept', titleKey: 'x', kind: 'approval' })    // sin tecla sí
  assert.deepEqual(r.bindingsFor('approval.accept'), [])
})

test('Windows: Ctrl+K abre la paleta; Meta+K no. macOS: ⌘K sí; Ctrl+K no', () => {
  let { r, calls } = setup('windows')
  assert.equal(r.handleKey(win({ key: 'k' }))?.id, 'app.palette.toggle')
  assert.equal(r.handleKey(mac({ key: 'k' })), null)
  assert.deepEqual(calls, ['palette']);
  ({ r, calls } = setup('mac'))
  assert.equal(r.handleKey(mac({ key: 'k' }))?.id, 'app.palette.toggle')
  assert.equal(r.handleKey(win({ key: 'k' })), null)
  assert.deepEqual(calls, ['palette'])
})

test('teclado, paleta y botón disparan UNA vez la misma acción por execute()', () => {
  const { r, calls } = setup('windows')
  r.handleKey(win({ key: ',' }))
  r.execute('app.settings.toggle', {}, 'palette')
  r.execute('app.settings.toggle', {}, 'button')
  assert.deepEqual(calls, ['settings', 'settings', 'settings'])
  const acts = registryActions(r, { t: (k) => `T:${k}`, ctx: {} })
  assert.deepEqual(acts.map(a => a.id), ['app.settings.toggle'])
  assert.equal(acts[0].label, 'T:pal.sc_settings')
  assert.deepEqual(acts[0].hint, ['Ctrl', ','])
  acts[0].run()
  assert.equal(calls.length, 4)
  assert.equal(filterActions(acts, 'ajustes').length, 1)    // la paleta lo encuentra por palabra clave
  assert.equal(filterActions(acts, 'zzz').length, 0)
})

test('comando deshabilitado: no se invoca ni se consume la tecla', () => {
  const { r, calls } = setup('windows')
  const e = ev({ key: 'Escape' })
  assert.equal(r.handleKey(e, { settingsOpen: false }), null)
  assert.equal(e.prevented, 0)
  assert.equal(r.handleKey(ev({ key: 'Escape' }), { settingsOpen: true, settingsClosing: true }), null)
  assert.deepEqual(r.execute('app.settings.close', {}), { ok: false, reason: 'disabled' })
  assert.deepEqual(r.execute('nope'), { ok: false, reason: 'unknown' })
  assert.equal(r.handleKey(ev({ key: 'Escape' }), { settingsOpen: true })?.id, 'app.settings.close')
  assert.deepEqual(calls, ['close'])
  // sin handler enlazado tampoco
  const r2 = createDefaultRegistry({ platform: 'windows' })
  assert.equal(r2.handleKey(win({ key: 'k' })), null)
})

test('preventDefault solo si se consume (Escape de ajustes no lo llama, Ctrl+K sí)', () => {
  const { r } = setup('windows')
  const k = win({ key: 'k' }); r.handleKey(k); assert.equal(k.prevented, 1)
  const esc = ev({ key: 'Escape' }); r.handleKey(esc, { settingsOpen: true }); assert.equal(esc.prevented, 0)   // comportamiento previo: Esc no se prevenía
  const otra = win({ key: 'j' }); assert.equal(r.handleKey(otra), null); assert.equal(otra.prevented, 0)
})

test('event.repeat: una tecla mantenida no repite el comando', () => {
  const { r, calls } = setup('windows')
  for (let i = 0; i < 10; i++) r.handleKey(win({ key: 'k' }, { repeat: i > 0 }))
  assert.deepEqual(calls, ['palette'])
  const rep = win({ key: 'k' }, { repeat: true }); const res = r.handleKey(rep)
  assert.deepEqual(res, { id: 'app.palette.toggle', consumed: true, ran: false, reason: 'repeat' })
  assert.equal(rep.prevented, 1)                                          // se traga para que el navegador no actúe
  // repeatable:true sí repite
  const r2 = createRegistry({ platform: 'windows' }); let n = 0
  r2.register({ id: 'x.rep', titleKey: 't', bindings: ['Primary+J'], repeatable: true }); r2.bindHandlers({ 'x.rep': () => n++ })
  for (let i = 0; i < 3; i++) r2.handleKey(win({ key: 'j' }, { repeat: true }))
  assert.equal(n, 3)
})

test('IME / AltGr / teclas muertas no disparan comandos', () => {
  const { r, calls } = setup('windows')
  assert.equal(r.handleKey(win({ key: 'k', isComposing: true })), null)
  assert.equal(r.handleKey(win({ key: 'k', keyCode: 229 })), null)
  assert.equal(r.handleKey(ev({ key: '@', ctrlKey: true, altKey: true })), null)          // AltGr+2
  assert.equal(r.handleKey(ev({ key: 'k', ctrlKey: true, altKey: true })), null)          // AltGr+K no es Ctrl+K
  assert.equal(r.handleKey(win({ key: 'Dead' })), null)
  assert.deepEqual(calls, [])
})

test('terminal: Ctrl+K y Ctrl+C no se roban; «detener todo» sí funciona', () => {
  const { r, calls } = setup('windows')
  const t = el({ tag: 'TEXTAREA', terminal: true })
  assert.equal(r.handleKey(win({ key: 'k', target: t })), null)
  const c = win({ key: 'c', target: t }); assert.equal(r.handleKey(c), null); assert.equal(c.prevented, 0)
  assert.equal(r.handleKey(ev({ key: '.', ctrlKey: true, shiftKey: true, target: t }))?.id, 'app.emergency.stop')
  assert.deepEqual(calls, ['emergency'])
  // fuera del terminal, la paleta funciona desde el compositor/editor y desde un modal
  assert.equal(r.handleKey(win({ key: 'k', target: el({ tag: 'TEXTAREA' }) }))?.id, 'app.palette.toggle')
  assert.equal(r.handleKey(win({ key: 'k', target: el({ tag: 'INPUT', modal: true }) }))?.id, 'app.palette.toggle')
})

test('si otro controlador ya hizo preventDefault (p. ej. el terminal), no se actúa', () => {
  const { r, calls } = setup('windows')
  assert.equal(r.handleKey(win({ key: 'k' }, { defaultPrevented: true })), null)
  assert.deepEqual(calls, [])
})

test('Cmd+` / Cmd+Space / Alt+F4 / Ctrl+C no son capturables ni registrables', () => {
  const { r, calls } = setup('mac')
  for (const e of [mac({ key: '`' }), mac({ key: ' ' }), ev({ key: 'F4', altKey: true }), mac({ key: 'Tab' })]) assert.equal(r.handleKey(e), null)
  assert.deepEqual(calls, [])
  assert.throws(() => r.register({ id: 'x.tick', titleKey: 't', bindings: ['Meta+`'] }), /reserved/)
  assert.throws(() => r.register({ id: 'x.term', titleKey: 't', scope: 'terminal', bindings: ['Ctrl+C'] }), /reserved/)
})

test('teclas imprimibles a pelo no actúan con el foco en un control de texto', () => {
  const r = createRegistry({ platform: 'windows' }); let n = 0
  r.register({ id: 'ed.jump', titleKey: 't', scope: 'editor', bindings: ['j'] }); r.bindHandlers({ 'ed.jump': () => n++ })
  assert.equal(r.handleKey(ev({ key: 'j', target: el({ tag: 'TEXTAREA' }) })), null)     // escribiendo: no
  assert.equal(n, 0)
  assert.equal(r.handleKey(ev({ key: 'j', target: el({ tag: 'DIV', ds: 'editor' }) })), null)   // editor marcado = texto
  // ámbito: un comando de editor no salta desde la app
  assert.equal(r.handleKey(ev({ key: 'j', target: el({ tag: 'BUTTON' }) })), null)
})

test('perfil: remapear, exportar/importar, restaurar', () => {
  const { r, calls } = setup('windows')
  const res = r.setProfile({ ...emptyProfile(), bindings: { 'app.palette.toggle': ['Primary+P'] } })
  assert.deepEqual(res, { applied: 1, rejected: [] })
  assert.equal(r.handleKey(win({ key: 'k' })), null)
  assert.equal(r.handleKey(win({ key: 'p' }))?.id, 'app.palette.toggle')
  assert.deepEqual(r.bindingsFor('app.palette.toggle'), ['Primary+p'])
  const json = r.exportProfile()
  const r2 = createDefaultRegistry({ platform: 'mac' }); r2.bindHandlers({ 'app.palette.toggle': () => calls.push('p2') })
  assert.deepEqual(r2.importProfile(json).rejected, [])
  assert.equal(r2.handleKey(mac({ key: 'p' }))?.id, 'app.palette.toggle')                // el perfil es portable: Primary se resuelve por SO
  r.resetDefaults('app.palette.toggle')
  assert.equal(r.handleKey(win({ key: 'k' }))?.id, 'app.palette.toggle')
  r.setProfile({ ...emptyProfile(), bindings: { 'app.palette.toggle': null } })           // desasignar
  assert.equal(r.handleKey(win({ key: 'k' })), null)
  r.resetDefaults()
  assert.deepEqual(r.getProfile().bindings, {})
})

test('perfil: rechaza conflicto, reservadas, desconocidos, aprobación con tecla y JSON roto', () => {
  const { r } = setup('windows')
  const res = r.setProfile({ ...emptyProfile(), bindings: {
    'app.palette.toggle': ['Primary+,'],                 // choca con ajustes
    'app.settings.toggle': ['Alt+F4'],                   // reservada
    'nope.cmd': ['Primary+Q'],                           // desconocido
  } })
  const reasons = Object.fromEntries(res.rejected.map(x => [x.id, x.reason]))
  assert.match(reasons['app.palette.toggle'], /^conflict:app\.settings\.toggle$/)
  assert.equal(reasons['app.settings.toggle'], 'reserved-os')
  assert.equal(reasons['nope.cmd'], 'unknown-command')
  assert.deepEqual(r.conflicts(), [])
  assert.equal(r.handleKey(win({ key: ',' }))?.id, 'app.settings.toggle')
  assert.equal(r.handleKey(win({ key: 'k' }))?.id, 'app.palette.toggle')      // lo rechazado no deja al comando sin tecla
  r.register({ id: 'approval.accept', titleKey: 't', kind: 'approval' })
  assert.equal(r.setProfile({ ...emptyProfile(), bindings: { 'approval.accept': ['Enter'] } }).rejected[0].reason, 'approval-no-key')
  assert.equal(r.handleKey(ev({ key: 'Enter' })), null)
  assert.equal(r.importProfile('{roto').rejected[0].reason, 'invalid-json')
  assert.equal(r.importProfile({ version: 7 }).rejected[0].reason, 'invalid-profile')
})

test('perfil: intercambiar dos teclas entre comandos es válido', () => {
  const { r } = setup('windows')
  const res = r.setProfile({ ...emptyProfile(), bindings: { 'app.palette.toggle': ['Primary+,'], 'app.settings.toggle': ['Primary+K'] } })
  assert.deepEqual(res.rejected, [])
  assert.equal(r.handleKey(win({ key: 'k' }))?.id, 'app.settings.toggle')
})

test('perfil persistente: guardar y cargar en otro registro', () => {
  const mem = new Map(); const store = { setItem: (k, v) => mem.set(k, v), getItem: (k) => mem.get(k) ?? null }
  const a = createDefaultRegistry({ platform: 'windows', store })
  a.setProfile({ ...emptyProfile(), bindings: { 'app.settings.toggle': ['Primary+;'] } })
  assert.equal(a.saveProfile(), true)
  const b = createDefaultRegistry({ platform: 'windows', store })
  assert.deepEqual(b.loadProfile().rejected, [])
  assert.deepEqual(b.bindingsFor('app.settings.toggle'), ['Primary+;'])
  assert.equal(createDefaultRegistry({ platform: 'windows', store: { getItem: () => null } }).loadProfile(), null)
})

test('la aprobación de efectos no tiene tecla global: ningún builtin es de aprobación ni usa Enter/Space/y/a', () => {
  for (const c of BUILTIN_COMMANDS) assert.notEqual(c.kind, 'approval')
  const bound = createDefaultRegistry({ platform: 'windows' }).snapshot().flatMap(s => s.bindings.windows)
  for (const b of bound) assert.ok(!/^(Enter|Space| |y|a|n)$/i.test(b), b)
})
