import test from 'node:test'
import assert from 'node:assert/strict'
import { commitRows, fmtAmount, canActivate, activateBody, templateBody, templateProblem } from '../src/services/policyrules.js'
import { cardRows, canSession, riskKey } from '../src/services/approvalcard.js'

const C = { tool: 'mcp__crm__send_quote', kind: 'quote', text: 'Reforma: ' + 'x'.repeat(5000), subject: 'Presupuesto 42',
  recipients: ['ana@cliente.es', 'b@cliente.es'], amount: 1200, currency: 'EUR', amount_raw: '1200', fingerprint: 'abcdef0123456789' }

test('NEW-42: la tarjeta muestra clase, destinatarios, importe y texto exacto sin recortar', () => {
  const r = commitRows(C)
  assert.equal(r.find(x => x.id === 'c:kind').value, 'commit.kind_quote')
  assert.equal(r.find(x => x.id === 'c:recipients').value, 'ana@cliente.es\nb@cliente.es')
  assert.equal(r.find(x => x.id === 'c:amount').value, '1200 EUR')
  assert.equal(r.find(x => x.id === 'c:text').value.length, C.text.length)
})
test('NEW-42: importe ilegible y sin destinatario se marcan', () => {
  assert.equal(fmtAmount({ amount: null, amount_raw: 'mil' }), 'mil (?)')
  const r = commitRows({ ...C, recipients: [], amount: null, amount_raw: 'mil' })
  assert.equal(r.find(x => x.id === 'c:recipients').warn, true)
  assert.equal(r.find(x => x.id === 'c:amount').warn, true)
})
test('NEW-42: en la tarjeta de aprobación el compromiso va primero y nunca se ofrece «esta sesión»', () => {
  const card = { tool: C.tool, kind: 'commitment', risk: 'commitment', destination: { kind: 'other', value: C.tool }, args: { to: 'x' }, commitment: C }
  assert.equal(cardRows(card)[0].id, 'c:kind')
  assert.equal(canSession(card), false)
  assert.equal(riskKey('commitment'), 'commit.risk')
})
test('NEW-43: solo se activa una traducción entendida y sin conflictos, con su huella', () => {
  const ok = { ok: true, text: 'nunca borrar', fingerprint: 'f1', conflicts: [] }
  assert.equal(canActivate(ok), true)
  assert.equal(canActivate({ ...ok, conflicts: ['contradice'] }), false)
  assert.equal(canActivate({ ok: false, clarify: '¿qué?' }), false)
  assert.deepEqual(activateBody(ok), { text: 'nunca borrar', fingerprint: 'f1' })
})
test('NEW-42: plantilla con límites desde el formulario', () => {
  const b = templateBody({ name: ' P ', kind: 'quote', tools: '*send_quote, x', recipients: '@Cliente.es; ana@b.es', max_amount: '1500,5', currency: 'eur' })
  assert.deepEqual(b, { name: 'P', kind: 'quote', tools: ['*send_quote', 'x'], allowed_recipients: ['@cliente.es', 'ana@b.es'], max_amount: 1500.5, currency: 'EUR' })
  assert.equal(templateProblem(b), '')
  assert.equal(templateProblem({ ...b, max_amount: null }), 'commit.err_amount')
  assert.equal(templateProblem({ ...b, allowed_recipients: ['*'] }), 'commit.err_recipients')
  assert.equal(templateProblem({ ...b, kind: 'send', max_amount: null }), '')
})
