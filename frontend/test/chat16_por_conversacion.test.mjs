import test from 'node:test'
import assert from 'node:assert/strict'

// 16-dic (Pau): «si sales de una conversación que está cargando y entras en una nueva, aparece como nueva, y si pides otra cosa te carga
// lo nuevo en lo anterior». Cada respuesta en curso pertenece a SU conversación.
globalThis.localStorage = { _m: new Map(), getItem(k) { return this._m.get(k) ?? null }, setItem(k, v) { this._m.set(k, String(v)) }, removeItem(k) { this._m.delete(k) } }
globalThis.fetch = async () => ({ ok: false, status: 404, json: async () => ({}) })
const C = await import('../src/stores/chat.js')

const conv = (id) => C.conversations().find(c => c.id === id)
const last = () => C.chatState.messages.at(-1)

test('nueva conversación mientras otra genera: no reutiliza la que carga y cada respuesta acaba en la suya', () => {
  const a = C.newConversation()
  C.addUserMessage('pregunta A')
  C.startAssistantMessage('rA')
  C.appendToken('Hola ', null, undefined, 'rA')
  assert.equal(C.streamContent(), 'Hola ')
  assert.ok(C.isConvStreaming(a))

  const b = C.newConversation()                                   // antes devolvía la MISMA (seguía «vacía» porque nada se guardaba)
  assert.notEqual(b, a)
  assert.equal(C.chatState.messages.length, 0)
  assert.equal(C.chatState.isStreaming, false)                    // la nueva no hereda el «generando» de la otra
  assert.equal(C.streamContent(), '')

  C.addUserMessage('pregunta B')
  C.startAssistantMessage('rB')
  C.appendToken('Soy B', null, undefined, 'rB')
  C.appendToken('desde A', null, undefined, 'rA')                 // llega texto de A con B abierta
  assert.equal(C.streamContent(), 'Soy B')                        // no se cuela en B

  C.finalizeMessage('rA', { ok: 1 })                              // A termina estando en B
  assert.equal(C.chatState.isStreaming, true)                     // B sigue generando
  assert.equal(last().id, 'rB')
  const ma = conv(a).messages
  assert.deepEqual(ma.map(m => m.role), ['user', 'assistant'])
  assert.equal(ma[1].content, 'Hola desde A')
  assert.equal(ma[0].content, 'pregunta A')
  assert.equal(conv(b).messages.some(m => m.content.includes('desde A')), false)

  C.finalizeMessage('rB', {})
  assert.equal(C.chatState.isStreaming, false)
  assert.equal(conv(b).messages.at(-1).content, 'Soy B')
})

test('volver a una conversación que sigue generando la muestra en curso con lo que ya llevaba', () => {
  const a = C.newConversation()
  C.addUserMessage('larga')
  C.startAssistantMessage('rL')
  C.appendToken('parte 1 ', null, undefined, 'rL')
  const b = C.newConversation()
  assert.notEqual(a, b)
  C.appendToken('parte 2', null, undefined, 'rL')                 // sigue llegando con otra abierta
  C.loadConversation(a)
  assert.equal(C.chatState.isStreaming, true)
  assert.equal(last().id, 'rL')
  assert.equal(last().streaming, true)
  assert.equal(C.streamContent(), 'parte 1 parte 2')
  C.appendToken(' y 3', null, undefined, 'rL')
  C.finalizeMessage('rL', {})
  assert.equal(conv(a).messages.at(-1).content, 'parte 1 parte 2 y 3')
  assert.equal(C.chatState.isStreaming, false)
})

test('conversaciones ya existentes: dos cargando a la vez no se mezclan y el error queda en la suya', () => {
  const x = C.newConversation(); C.addUserMessage('x1'); C.startAssistantMessage('rx1'); C.appendToken('X', null, undefined, 'rx1'); C.finalizeMessage('rx1', {})
  const y = C.newConversation(); C.addUserMessage('y1'); C.startAssistantMessage('ry1'); C.appendToken('Y', null, undefined, 'ry1'); C.finalizeMessage('ry1', {})
  C.loadConversation(x); C.addUserMessage('x2'); C.startAssistantMessage('rx2'); C.appendToken('X2', null, undefined, 'rx2')
  C.loadConversation(y); C.addUserMessage('y2'); C.startAssistantMessage('ry2')
  assert.equal(C.streamContent(), '')                              // la de Y empieza limpia
  C.appendToken('Y2', null, undefined, 'ry2')
  C.failMessage('rx2', 'se cortó')                                 // X falla con Y abierta
  assert.equal(C.chatState.isStreaming, true)
  assert.equal(C.streamContent(), 'Y2')
  C.finalizeMessage('ry2', {})
  assert.deepEqual(conv(x).messages.map(m => m.content), ['x1', 'X', 'x2', 'se cortó'])
  assert.equal(conv(x).messages.at(-1).error, true)
  assert.deepEqual(conv(y).messages.map(m => m.content), ['y1', 'Y', 'y2', 'Y2'])
  assert.deepEqual(C.inflightIds(), [])
})

test('el mensaje del usuario se guarda al enviarlo (la conversación ya no cuenta como vacía)', () => {
  const a = C.newConversation()
  C.addUserMessage('hola')
  assert.equal(conv(a).messages.length, 1)
  C.startAssistantMessage('rh'); C.finalizeMessage('rh', {})
})

// el sincronizador de chats reintenta con temporizadores: al acabar se sale con el código de las pruebas
test.after(() => setTimeout(() => process.exit(), 50))

test('cancelar y reenviar descarta texto, espera, cierre y error tardíos', () => {
  const id = C.newConversation()
  C.addUserMessage('antes')
  C.startAssistantMessage('cancelada')
  C.finalizeMessage('cancelada', { cancelled: true })
  C.addUserMessage('después')
  C.startAssistantMessage('vigente')
  C.appendToken('bien', null, null, 'vigente')
  C.appendToken('tarde', null, null, 'cancelada')
  C.showPlaceholder('antigua', null, 'cancelada')
  C.finalizeMessage('cancelada', {})
  C.failMessage('cancelada', 'fallo tardío')
  assert.equal(C.streamContent(), 'bien')
  assert.equal(C.streamPlaceholder(), null)
  assert.ok(C.inflightIds().includes(id))
  assert.ok(C.isRequestLive('vigente'))
  C.finalizeMessage('vigente', {})
  assert.equal(conv(id).messages.at(-1).content, 'bien')
  assert.ok(!C.inflightIds().includes(id))
})

test('las miniaturas y los estados de espera siguen al hilo original', () => {
  const id = C.newConversation()
  C.addUserMessage('foto', { images: [], files: [] })
  C.startAssistantMessage('foto1')
  const other = C.newConversation()
  C.addUserMessage('otro mensaje')
  C.startAssistantMessage('otro1')
  C.showPlaceholder('leyendo imagen', null, 'foto1')
  C.attachThumbnails('foto1', ['miniatura'])
  assert.equal(C.streamPlaceholder(), null)
  assert.equal(C.chatState.messages[0].attachments, undefined)
  assert.ok(C.inflightIds().includes(other))
  C.loadConversation(id)
  assert.equal(C.streamPlaceholder(), 'leyendo imagen')
  assert.deepEqual(C.chatState.messages[0].attachments.images, ['miniatura'])
  C.appendToken('ok', null, null, 'foto1')
  C.finalizeMessage('foto1', {})
  C.finalizeMessage('otro1', {})
})
