import test from 'node:test'
import assert from 'node:assert/strict'
import { score, filterActions, groupActions, step } from '../src/services/palette.js'

const A = [
  { id: 'new', group: 'Conversación', label: 'Nueva conversación', keywords: ['new chat'] },
  { id: 'inc', group: 'Conversación', label: 'Activar modo incógnito', keywords: ['incognito', 'privado'] },
  { id: 'mem', group: 'Ajustes', label: 'Abrir Memoria', keywords: ['memory'] },
  { id: 'off', group: 'Ajustes', label: 'Oculta', disabled: true },
]

test('sin consulta se muestran todas las habilitadas', () => {
  assert.deepEqual(filterActions(A, '').map(a => a.id), ['new', 'inc', 'mem'])
})
test('ignora tildes y mayúsculas', () => {
  assert.equal(filterActions(A, 'INCOGNITO')[0].id, 'inc')
  assert.equal(filterActions(A, 'conversacion')[0].id, 'new')
})
test('todas las palabras deben coincidir', () => {
  assert.equal(filterActions(A, 'nueva zzz').length, 0)
  assert.equal(filterActions(A, 'abrir memoria').length, 1)
})
test('prefijo de la etiqueta puntúa más que una coincidencia por palabra clave', () => {
  assert.ok(score(A[0], 'nueva') > score(A[0], 'chat'))
})
test('las deshabilitadas nunca salen', () => {
  assert.equal(filterActions(A, 'oculta').length, 0)
})
test('agrupa conservando el orden', () => {
  const g = groupActions(A.slice(0, 3))
  assert.deepEqual(g.map(x => x.group), ['Conversación', 'Ajustes'])
  assert.equal(g[0].items.length, 2)
})
test('step da la vuelta', () => {
  assert.equal(step(0, -1, 3), 2)
  assert.equal(step(2, 1, 3), 0)
  assert.equal(step(0, 1, 0), 0)
})
