// PMN-018: teclas por plataforma. Eventos simulados (NO hay macOS/Windows/IME reales en estas pruebas).
import test from 'node:test'
import assert from 'node:assert/strict'
import {
  detectPlatform, parseBinding, normalizeBinding, resolveBinding, bindingId, formatBinding, matchEvent,
  shouldIgnoreEvent, isImeComposing, validateBinding, reservedReason, focusInfo, saveProfile, loadProfile, emptyProfile, PROFILE_KEY,
} from '../src/services/keymap.js'

const ev = (o) => ({ key: '', code: '', ctrlKey: false, metaKey: false, altKey: false, shiftKey: false, ...o })
const el = ({ tag = 'DIV', terminal = false, modal = false, ds = null, editable = false } = {}) => ({
  tagName: tag, isContentEditable: editable,
  closest(sel) {
    if (sel.includes('.xterm')) return terminal ? this : null
    if (sel === '[data-keyscope]') return ds ? { getAttribute: () => ds } : null
    if (sel.includes('aria-modal')) return modal ? this : null
    return null
  },
})

test('detectPlatform', () => {
  assert.equal(detectPlatform({ platform: 'MacIntel' }), 'mac')
  assert.equal(detectPlatform({ userAgentData: { platform: 'macOS' } }), 'mac')
  assert.equal(detectPlatform({ platform: 'Win32' }), 'windows')
  assert.equal(detectPlatform({ platform: 'Linux x86_64', userAgent: 'X11' }), 'linux')
  assert.equal(detectPlatform({}), 'linux')
})

test('parseBinding / normalize / alias', () => {
  assert.deepEqual(parseBinding('Primary+Shift+.'), { mods: ['Primary', 'Shift'], key: '.' })
  assert.equal(normalizeBinding('shift+primary+k'), 'Primary+Shift+k')
  assert.equal(normalizeBinding('Primary+,'), 'Primary+,')
  assert.equal(normalizeBinding('Primary++'), 'Primary++')
  assert.equal(normalizeBinding('Esc'), 'Escape')
  assert.equal(parseBinding('Primary+Shift'), null)
  assert.equal(parseBinding('Primary+Primary+K'), null)
  assert.equal(parseBinding(''), null)
  assert.equal(parseBinding(null), null)
})

test('Primary = Meta en macOS y Ctrl en Windows/Linux (no «ctrl || meta»)', () => {
  assert.deepEqual(resolveBinding('Primary+K', 'mac'), { ctrl: false, meta: true, alt: false, shift: false, key: 'k' })
  assert.deepEqual(resolveBinding('Primary+K', 'windows'), { ctrl: true, meta: false, alt: false, shift: false, key: 'k' })
  assert.equal(matchEvent(ev({ key: 'k', metaKey: true }), 'Primary+K', 'mac'), true)
  assert.equal(matchEvent(ev({ key: 'k', ctrlKey: true }), 'Primary+K', 'mac'), false)
  assert.equal(matchEvent(ev({ key: 'k', ctrlKey: true }), 'Primary+K', 'windows'), true)
  assert.equal(matchEvent(ev({ key: 'k', metaKey: true }), 'Primary+K', 'windows'), false)
  assert.equal(matchEvent(ev({ key: 'k', ctrlKey: true }), 'Primary+K', 'linux'), true)
  // ambas a la vez tampoco
  assert.equal(matchEvent(ev({ key: 'k', ctrlKey: true, metaKey: true }), 'Primary+K', 'mac'), false)
  assert.equal(matchEvent(ev({ key: 'k', ctrlKey: true, metaKey: true }), 'Primary+K', 'windows'), false)
})

test('modificadores exactos y mayúsculas', () => {
  assert.equal(matchEvent(ev({ key: 'K', ctrlKey: true }), 'Primary+K', 'windows'), true)
  assert.equal(matchEvent(ev({ key: 'k', ctrlKey: true, shiftKey: true }), 'Primary+K', 'windows'), false)
  assert.equal(matchEvent(ev({ key: 'k', ctrlKey: true, altKey: true }), 'Primary+K', 'windows'), false)
  assert.equal(matchEvent(ev({ key: 'Escape' }), 'Escape', 'windows'), true)
  assert.equal(matchEvent(ev({ key: 'Escape', shiftKey: true }), 'Escape', 'windows'), false)
})

test('Primary+Shift+. admite «>» y el Period físico (teclado ES/US)', () => {
  const b = 'Primary+Shift+.'
  assert.equal(matchEvent(ev({ key: '.', ctrlKey: true, shiftKey: true }), b, 'windows'), true)
  assert.equal(matchEvent(ev({ key: '>', ctrlKey: true, shiftKey: true }), b, 'windows'), true)
  assert.equal(matchEvent(ev({ key: ':', code: 'Period', metaKey: true, shiftKey: true }), b, 'mac'), true)   // ES: Mayús+. = «:»
  assert.equal(matchEvent(ev({ key: '.', ctrlKey: true }), b, 'windows'), false)
  assert.equal(matchEvent(ev({ key: '.', shiftKey: true }), b, 'windows'), false)
})

test('Option+letra en macOS se compara por tecla física', () => {
  assert.equal(matchEvent(ev({ key: 'å', code: 'KeyA', altKey: true, metaKey: true }), 'Primary+Alt+A', 'mac'), true)
})

test('se ignoran IME, keyCode 229, teclas muertas y AltGr', () => {
  assert.equal(shouldIgnoreEvent(ev({ key: 'Enter', isComposing: true }), 'windows'), true)
  assert.equal(shouldIgnoreEvent(ev({ key: 'Process', keyCode: 229 }), 'mac'), true)
  assert.equal(shouldIgnoreEvent(ev({ key: 'Enter', keyCode: 229 }), 'mac'), true)
  assert.equal(shouldIgnoreEvent(ev({ key: 'Dead' }), 'mac'), true)
  assert.equal(shouldIgnoreEvent(ev({ key: '@', ctrlKey: true, altKey: true }), 'windows'), true)       // AltGr+2 en ES/Windows
  assert.equal(shouldIgnoreEvent(ev({ key: 'q', ctrlKey: true, altKey: true }), 'windows'), true)       // AltGr+Q (@ en DE)
  assert.equal(shouldIgnoreEvent({ ...ev({ key: '@' }), getModifierState: (m) => m === 'AltGraph' }, 'linux'), true)
  assert.equal(shouldIgnoreEvent(ev({ key: 'k', ctrlKey: true }), 'windows'), false)
  assert.equal(shouldIgnoreEvent(ev({ key: '@', altKey: true }), 'mac'), false)                         // Option+2 en mac: no es AltGr
  assert.equal(isImeComposing(ev({ isComposing: true })), true)
  assert.equal(isImeComposing(ev({ keyCode: 229 })), true)
  assert.equal(isImeComposing(ev({ key: 'Enter' })), false)
})

test('reservadas: SO, edición, PTY', () => {
  assert.equal(reservedReason('Meta+`', 'mac'), 'reserved-os')
  assert.equal(reservedReason('Cmd+Space', 'mac'), 'reserved-os')
  assert.equal(reservedReason('Alt+F4', 'windows'), 'reserved-os')
  assert.equal(reservedReason('Alt+Tab', 'windows'), 'reserved-os')
  assert.equal(reservedReason('Primary+C', 'windows'), 'reserved-edit')
  assert.equal(reservedReason('Primary+Shift+Z', 'mac'), 'reserved-edit')
  assert.equal(reservedReason('Ctrl+C', 'windows', 'terminal'), 'reserved-terminal')
  assert.equal(reservedReason('Ctrl+C', 'mac', 'terminal'), 'reserved-terminal')
  assert.equal(reservedReason('Primary+K', 'mac'), null)
  assert.equal(validateBinding('j', 'mac', 'app').reason, 'bare-printable')
  assert.equal(validateBinding('Shift+j', 'mac', 'app').reason, 'bare-printable')
  assert.equal(validateBinding('j', 'mac', 'editor').ok, true)
  assert.equal(validateBinding('F2', 'mac', 'app').ok, true)
  assert.equal(validateBinding('Primary+Shift', 'mac').reason, 'invalid')
})

test('bindingId detecta duplicados reales por plataforma', () => {
  assert.equal(bindingId('Primary+K', 'windows'), bindingId('Ctrl+K', 'windows'))
  assert.notEqual(bindingId('Primary+K', 'mac'), bindingId('Ctrl+K', 'mac'))
  assert.equal(bindingId('Primary+K', 'mac'), bindingId('Cmd+K', 'mac'))
})

test('formatBinding por SO', () => {
  assert.deepEqual(formatBinding('Primary+Shift+.', 'mac'), ['⇧', '⌘', '.'])
  assert.deepEqual(formatBinding('Primary+K', 'windows'), ['Ctrl', 'K'])
  assert.deepEqual(formatBinding('Escape', 'linux'), ['Esc'])
})

test('focusInfo: terminal, modal, compositor, editor, app', () => {
  assert.deepEqual(focusInfo(null), { scope: 'app', text: false })
  assert.deepEqual(focusInfo(el({ tag: 'BUTTON' })), { scope: 'app', text: false })
  assert.deepEqual(focusInfo(el({ tag: 'TEXTAREA' })), { scope: 'editor', text: true })
  assert.deepEqual(focusInfo(el({ tag: 'DIV', editable: true })), { scope: 'editor', text: true })
  assert.deepEqual(focusInfo(el({ tag: 'TEXTAREA', ds: 'compositor' })), { scope: 'compositor', text: true })
  assert.deepEqual(focusInfo(el({ tag: 'INPUT', modal: true })), { scope: 'modal', text: true })
  assert.deepEqual(focusInfo(el({ tag: 'TEXTAREA', terminal: true })), { scope: 'terminal', text: true })
})

test('perfil: guardar/cargar con almacén simulado; versión errónea se ignora', () => {
  const mem = new Map(); const store = { setItem: (k, v) => mem.set(k, v), getItem: (k) => mem.get(k) ?? null }
  const p = { ...emptyProfile(), bindings: { 'app.palette.toggle': ['Primary+P'] } }
  assert.equal(saveProfile(p, { store }), true)
  assert.deepEqual(loadProfile({ store }), p)
  mem.set(PROFILE_KEY, JSON.stringify({ version: 99, bindings: {} }))
  assert.equal(loadProfile({ store }), null)
  mem.set(PROFILE_KEY, '{no json')
  assert.equal(loadProfile({ store }), null)
  assert.equal(loadProfile({ store: null }), null)
})
