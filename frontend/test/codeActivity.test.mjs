import test from 'node:test'
import assert from 'node:assert/strict'
import { codeActivity } from '../src/services/codeActivity.js'

test('El calendario conserva el último lunes de un año bisiesto iniciado en domingo', () => {
  const { days, columns } = codeActivity([], 2012)
  assert.equal(days.length, 366)
  assert.equal(columns, 54)
  assert.equal(days.at(-1).row, 0)
})

test('Solo cuenta sesiones públicas de Code en su día local', () => {
  const session = { kind: 'code', createdAt: new Date(2026, 0, 1, 0, 1).toISOString() }
  const { days, total } = codeActivity([session, { ...session, incognito: true },
    { ...session, kind: 'chat' }, { ...session, createdAt: new Date(2025, 11, 31) }], 2026)
  assert.equal(days.length, 365)
  assert.equal(total, 1)
  assert.equal(days[0].count, 1)
})
