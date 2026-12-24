// CC-09 · ciclo rápido Mayús+Tab: solo dentro del compositor, nunca hay «saltar», y el chip usa claves existentes.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { MODES, cycle, isCycleKey, handleCycleKey, normalize } from '../src/services/permmode.js'

test('no existe el modo saltar y ningún ciclo llega a él', () => {
  assert.deepEqual(MODES, ['ask', 'accept_edits', 'auto', 'plan'])
  let m = 'ask'
  for (let i = 0; i < 10; i++) { m = cycle(m); assert.ok(MODES.includes(m)) }
  for (const raro of ['bypass', 'skip', 'bypassPermissions', 'dont_ask']) assert.equal(normalize(raro), 'ask')
})
test('Mayús+Tab cicla; Tab, Ctrl+Mayús+Tab o composición no', () => {
  const ev = (o) => ({ key: 'Tab', shiftKey: true, preventDefault() { this.stopped = true }, ...o })
  const got = []
  assert.equal(handleCycleKey(ev({}), 'ask', (m) => got.push(m)), true)
  assert.deepEqual(got, ['accept_edits'])
  assert.equal(isCycleKey(ev({ shiftKey: false })), false)
  assert.equal(isCycleKey(ev({ ctrlKey: true })), false)
  assert.equal(isCycleKey(ev({ isComposing: true })), false)
  assert.equal(isCycleKey(null), false)
})
test('PermModeChip usa solo claves ct existentes', () => {
  const src = readFileSync(new URL('../src/services/cc2Text.js', import.meta.url), 'utf8')
  const jsx = readFileSync(new URL('../src/components/PermModeChip.jsx', import.meta.url), 'utf8')
  for (const m of jsx.matchAll(/ct\('([a-z_.]+)'/g)) assert.ok(src.includes(`'${m[1]}'`), m[1])
})
