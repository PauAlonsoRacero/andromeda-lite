import test from 'node:test'
import assert from 'node:assert/strict'
import { effectiveView, styleFields, buildFork, archive, unarchive, expired, visible, archiveWarning, menuItems, normalizeView } from '../src/services/sessionmenu.js'

const conv = () => ({ id: 'c1', title: 'Arreglar login', kind: 'code', favorite: true, code: { folderId: 'F1', permission: 'ask' },
  messages: [{ id: 'a', role: 'user', content: 'hola' }, { id: 'b', role: 'assistant', content: 'ok', metadata: { agent_cp: 4, thinking: 'x' }, branches: { tails: [[{ id: 'z' }]], cur: 0 } }, { id: 'c', role: 'user', content: 'sigue' }] })

test('vista: razonamiento solo si el modelo lo expuso', () => {
  assert.equal(effectiveView('reasoning', conv().messages), 'reasoning')
  assert.equal(effectiveView('reasoning', [{ role: 'assistant', content: 'x' }]), 'normal')
  assert.equal(effectiveView('detailed', []), 'detailed')
  assert.equal(normalizeView('rara'), 'normal')
})
test('estilo de sesión manda sobre el global y solo toca campos de estilo', () => {
  assert.deepEqual(styleFields({ outputStyle: 'concise' }, 'tutor'), { response_style: 'concise', style_custom: null })
  assert.deepEqual(styleFields({}, 'tutor'), { response_style: 'tutor', style_custom: null })
  assert.deepEqual(Object.keys(styleFields({ outputStyle: 'formal' }, 'normal')).sort(), ['response_style', 'style_custom'])
})
test('bifurcar: copia hasta el mensaje, carpeta propia explícita, sin ramas ni puntos de control, origen anotado', () => {
  const c = conv()
  const f = buildFork(c, 1, JSON.parse(JSON.stringify(c.messages)), { folderId: 'F2', id: 'n1', now: 0 })
  assert.equal(f.messages.length, 2)
  assert.equal(f.code.folderId, 'F2'); assert.equal(c.code.folderId, 'F1')
  assert.deepEqual(f.origin, { conv: 'c1', title: 'Arreglar login', index: 1 }); assert.equal(f.forkPoint, 1)
  assert.equal(f.messages[1].branches, undefined); assert.equal(f.messages[1].metadata.agent_cp, undefined); assert.equal(f.messages[1].metadata.thinking, 'x')
  assert.equal(f.favorite, undefined); assert.ok(f.title.startsWith('↳'))
  assert.equal(c.messages.length, 3)                                         // el original no cambia
})
test('bifurcar exige carpeta elegida en Code y un índice válido', () => {
  const c = conv()
  assert.throws(() => buildFork(c, 1, c.messages, { id: 'x', now: 0 }), /fork_needs_folder/)
  assert.throws(() => buildFork(c, 9, c.messages, { folderId: 'F', id: 'x', now: 0 }), /fork_bad_index/)
})
test('archivar conserva la sesión con plazo; desarchivar la devuelve; solo caducan las archivadas vencidas', () => {
  const now = 1_000_000
  const a = archive(conv(), now, 30)
  assert.equal(a.archived, true); assert.equal(a.messages.length, 3); assert.equal(a.code.folderId, 'F1')
  assert.deepEqual(expired([a], now + 29 * 86400000), [])
  assert.equal(expired([a], now + 30 * 86400000).length, 1)
  assert.equal(expired([conv()], now + 999 * 86400000).length, 0)
  assert.deepEqual(visible([a, conv()]).map(x => x.archived), [undefined])
  assert.equal(unarchive(a).archived, undefined)
})
test('aviso de cambios sin guardar', () => {
  assert.deepEqual(archiveWarning({ repo: true, files: [{ path: 'a' }] }), { needsConfirm: true, count: 1 })
  assert.equal(archiveWarning({ repo: false }).needsConfirm, false)
  assert.equal(archiveWarning(null).needsConfirm, false)
})
test('menú: «Abrir en» sin carpeta y bifurcar sin mensajes están desactivados', () => {
  const m = Object.fromEntries(menuItems({ messages: [] }).map(i => [i.id, i]))
  assert.equal(m.open.disabled, true); assert.equal(m.fork.disabled, true); assert.equal(m.delete.danger, true)
  assert.equal(Object.fromEntries(menuItems(conv()).map(i => [i.id, i])).open.disabled, false)
})
