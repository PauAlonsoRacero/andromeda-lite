import test from 'node:test'
import assert from 'node:assert/strict'
import { versionLabel } from '../src/widgets/skillHistory.js'

test('versionLabel formatea fechas válidas y deja pasar lo demás', () => {
  assert.notEqual(versionLabel('20261020T122332-198926'), '20261020T122332-198926')
  assert.ok(/2026/.test(versionLabel('20261020T122332-198926')))
  assert.equal(versionLabel('raro'), 'raro')
  assert.equal(versionLabel(null), '')
})
