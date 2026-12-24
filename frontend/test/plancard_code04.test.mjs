import test from 'node:test'
import assert from 'node:assert/strict'
import { normalize, parseSteps, toText, proposalOf, isEdited, cardState } from '../src/services/plancard.js'

const PLAN = '1. Leer src/app.py\n2. Añadir la función saludo\n3. Ejecutar las pruebas'

test('parseSteps y toText', () => {
  assert.deepEqual(parseSteps(PLAN), ['Leer src/app.py', 'Añadir la función saludo', 'Ejecutar las pruebas'])
  assert.equal(toText(['a', 'b']), '1. a\n2. b')
  assert.deepEqual(parseSteps('- uno\n* dos\ntexto'), ['uno', 'dos'])
})
test('normalize coincide con la huella del servidor (espacios y líneas vacías)', () => {
  assert.equal(normalize('  1. Leer  x \r\n\n2. y\n'), '1. Leer x\n2. y')
})
test('proposalOf: solo en modo plan, turno correcto y con pasos', () => {
  assert.equal(proposalOf({ permission: 'plan', status: 'done', text: PLAN }).steps.length, 3)
  assert.equal(proposalOf({ permission: 'ask', status: 'done', text: PLAN }), null)
  assert.equal(proposalOf({ permission: 'plan', status: 'error', text: PLAN }), null)
  assert.deepEqual(proposalOf({ permission: 'plan', status: 'done', text: 'sin pasos' }), { text: 'sin pasos', steps: [] })   // prosa: también hay tarjeta
  assert.equal(proposalOf({ permission: 'plan', status: 'done', text: '  \n ' }), null)
})
test('isEdited ignora el espaciado pero detecta cambios reales', () => {
  assert.equal(isEdited(PLAN, PLAN + '\n'), false)
  assert.equal(isEdited(PLAN, PLAN.replace('saludo', 'adios')), true)
})
test('cardState: un plan editado vuelve a pendiente; la decisión manda', () => {
  assert.equal(cardState({ text: PLAN }, PLAN), 'proposed')
  assert.equal(cardState({ text: PLAN }, PLAN + ' x'), 'edited')
  assert.equal(cardState({ text: PLAN, decision: { status: 'approved' } }, PLAN), 'approved')
  assert.equal(cardState({ text: PLAN, decision: { status: 'rejected' } }, PLAN), 'rejected')
})
