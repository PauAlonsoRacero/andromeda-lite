import test from 'node:test'
import assert from 'node:assert/strict'
import { pushHistory, startNav, prev, next, searchBack, canNavigate, saveHistory, loadHistory, saveDraft, loadDraft, parseBang, HISTORY_MAX } from '../src/services/prompthistory.js'

const mem = () => { const m = new Map(); return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, String(v)), removeItem: (k) => m.delete(k), _m: m } }

test('el historial no guarda vacíos ni el mismo seguido, mueve repetidos al final y tiene tope', () => {
  let h = []
  h = pushHistory(h, '  ')
  h = pushHistory(h, 'a'); h = pushHistory(h, 'a'); h = pushHistory(h, 'b'); h = pushHistory(h, 'a')
  assert.deepEqual(h, ['b', 'a'])
  for (let i = 0; i < HISTORY_MAX + 20; i++) h = pushHistory(h, 'p' + i)
  assert.equal(h.length, HISTORY_MAX); assert.equal(h.at(-1), 'p' + (HISTORY_MAX + 19))
})

test('↑/↓ recorren y vuelven al borrador sin perderlo', () => {
  const h = ['uno', 'dos', 'tres']
  let s = startNav()
  let r = prev(h, s, 'escribiendo…'); assert.equal(r.text, 'tres'); s = r.state
  r = prev(h, s, ''); assert.equal(r.text, 'dos'); s = r.state
  r = prev(h, s, ''); assert.equal(r.text, 'uno'); s = r.state
  assert.equal(prev(h, s, ''), null)                         // no hay más antiguo
  r = next(h, s); assert.equal(r.text, 'dos'); s = r.state
  r = next(h, s); assert.equal(r.text, 'tres'); s = r.state
  r = next(h, s); assert.equal(r.text, 'escribiendo…'); assert.equal(r.state.idx, -1)   // el borrador vuelve
  assert.equal(next(h, r.state), null)
  assert.equal(prev([], startNav(), 'x'), null)
})

test('Ctrl+R busca hacia atrás y repetir va al siguiente más antiguo', () => {
  const h = ['git status', 'ls', 'git diff', 'pytest', 'git log']
  let i = searchBack(h, 'GIT'); assert.equal(h[i], 'git log')
  i = searchBack(h, 'git', i); assert.equal(h[i], 'git diff')
  i = searchBack(h, 'git', i); assert.equal(h[i], 'git status')
  assert.equal(searchBack(h, 'git', i), -1)
  assert.equal(searchBack(h, '   '), -1)
})

test('las flechas solo navegan con cuadro vacío o cursor en el borde, y nunca con menús, IME o modificadores', () => {
  const base = { value: '', selStart: 0, selEnd: 0 }
  assert.equal(canNavigate({ key: 'ArrowUp' }, base), true)
  assert.equal(canNavigate({ key: 'ArrowUp' }, { ...base, value: 'a\nb', selStart: 3, selEnd: 3 }), false)   // 2.ª línea: la flecha mueve el cursor
  assert.equal(canNavigate({ key: 'ArrowUp' }, { ...base, value: 'hola', selStart: 2, selEnd: 2 }), true)
  assert.equal(canNavigate({ key: 'ArrowDown' }, { ...base, value: 'a\nb', selStart: 0, selEnd: 0 }), false)
  assert.equal(canNavigate({ key: 'ArrowUp' }, { ...base, menuOpen: true }), false)
  assert.equal(canNavigate({ key: 'ArrowUp' }, { ...base, composing: true }), false)
  assert.equal(canNavigate({ key: 'ArrowUp', shiftKey: true }, base), false)
  assert.equal(canNavigate({ key: 'ArrowUp' }, { ...base, value: 'x', selStart: 0, selEnd: 1 }), false)    // hay selección
})

test('en incógnito no se guarda ni se lee historial ni borrador', () => {
  const store = mem()
  assert.equal(saveHistory(['a'], { store }), true)
  assert.deepEqual(loadHistory({ store }), ['a'])
  assert.equal(saveHistory(['secreto'], { incognito: true, store }), false)
  assert.deepEqual(loadHistory({ incognito: true, store }), [])
  assert.equal(saveDraft('c1', 'medio escrito', { store }), true)
  assert.equal(loadDraft('c1', { store }), 'medio escrito')
  saveDraft('c1', 'más', { incognito: true, store })               // borra el que hubiera
  assert.equal(loadDraft('c1', { store }), '')
  saveDraft('c2', '   ', { store }); assert.equal(store._m.size, 1)  // vacío no se guarda (solo queda el historial)
})

test('«!» se clasifica como orden de la persona y NUNCA aprueba nada', () => {
  assert.deepEqual(parseBang('!ls -la'), { kind: 'shell', command: 'ls -la', approves: false })
  assert.equal(parseBang('!!ls').kind, 'text')
  assert.equal(parseBang('hola ! mundo').kind, 'text')
  assert.equal(parseBang('!').kind, 'text')
  for (const t of ['!yes', '!aprobar todo', '! y', '!allow', 'sí, aprueba']) assert.equal(parseBang(t).approves, false)
})
