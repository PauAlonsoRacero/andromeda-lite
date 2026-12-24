import test from 'node:test'
import assert from 'node:assert/strict'

// 23-dic: en incógnito el chat acababa en el historial, en la caché del navegador y en chats.db, aunque Ajustes promete lo contrario.
globalThis.localStorage = { _m: new Map(), getItem(k) { return this._m.get(k) ?? null }, setItem(k, v) { this._m.set(k, String(v)) }, removeItem(k) { this._m.delete(k) } }
const enviado = []
globalThis.fetch = async (url, o = {}) => { enviado.push(String(url) + ' ' + (o.body || '')); return { ok: true, status: 200, json: async () => ({}) } }
const C = await import('../src/stores/chat.js')
const { filterByKind } = await import('../src/services/convKind.js')
const { storedValue } = await import('../src/services/clientlog.js')
const guardado = () => { C.flushConversationsNow(); return [...localStorage._m.values()].join('') + enviado.join('') }
const responde = (id, texto) => { C.startAssistantMessage(id, true); C.appendToken(texto, null, undefined, id); C.finalizeMessage(id, {}) }

test('sobre un chat guardado: sigue con su contexto en una copia privada y el original queda intacto', async () => {
  const a = C.newConversation(); C.addUserMessage('membrillo'); responde('r1', 'hola')
  C.setPrivateMode(true)
  C.addUserMessage('zarzamora'); responde('r2', 'secreta')
  assert.notEqual(C.activeConvId(), a)
  assert.deepEqual(C.chatState.messages.map(m => m.content), ['membrillo', 'hola', 'zarzamora', 'secreta'])
  assert.equal(C.conversations().find(c => c.id === a).messages.length, 2)
  assert.ok(!filterByKind(C.conversations(), 'chat').some(c => c.private))
  await C.settleConversationsSync()
  assert.match(guardado(), /membrillo/); assert.doesNotMatch(guardado(), /zarzamora|secreta/)
})

test('chat nuevo en incógnito: no se guarda, y al salir desaparece de la memoria y de la pantalla', async () => {
  C.newConversation(); C.addUserMessage('zarzamora dos'); responde('r3', 'vale')
  C.setPrivateMode(false)
  assert.ok(!C.conversations().some(c => c.private))
  assert.equal(C.chatState.messages.length, 0)
  C.addUserMessage('kiwi'); await C.settleConversationsSync()
  assert.match(guardado(), /kiwi/); assert.doesNotMatch(guardado(), /zarzamora/)
})

test('el registro de diagnóstico no lleva el contenido guardado en el navegador', () => {
  assert.equal(storedValue('andromeda_theme', 'dark'), 'dark')
  assert.equal(storedValue('andromeda_conversations', '[{"title":"mi secreto"}]'), '[24 caracteres]')
  assert.equal(storedValue('andromeda_prompt_history', 'secreto'), '[7 caracteres]')
})
