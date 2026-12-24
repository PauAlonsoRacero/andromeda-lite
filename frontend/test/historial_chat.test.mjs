import test from 'node:test'
import assert from 'node:assert/strict'
import { codeHistory, CHAT_LIMITS } from '../src/services/codeSession.js'

test('el chat manda los turnos enteros, no 500 caracteres', () => {
  const largo = 'x'.repeat(1500) + 'LUNA-42' + 'y'.repeat(3000)
  const h = codeHistory([{ role: 'user', content: largo }, { role: 'assistant', content: 'ok' }], 'sigue', null, CHAT_LIMITS)
  assert.equal(h[0].content, largo)
})

test('entran más de 8 mensajes, con tope, y no se repite el mensaje actual ni entran errores', () => {
  const ms = Array.from({ length: 80 }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', content: `m${i}` }))
  const h = codeHistory([...ms, { role: 'assistant', content: 'fallo', error: true }, { role: 'user', content: 'sigue' }], 'sigue', null, CHAT_LIMITS)
  assert.equal(h.length, CHAT_LIMITS.max)
  assert.equal(h.at(-1).content, 'm79')
})
