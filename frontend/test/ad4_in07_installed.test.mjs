// AD4 IN-07: lógica pura de la pantalla «Instalado» + paridad de claves i18n pmn.ins_* en los 6 idiomas.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { daysAgo, usageState, viewRows, savings, fmtTokens } from '../src/services/installed.js'

const rep = {
  unused_days: 30, usage_known: true,
  plugins: [
    { id: 'b', enabled: true, tokens_always: 50, usage_known: true, last_used: 1, days_since_use: 40, unused: true },
    { id: 'a', enabled: true, tokens_always: 200, usage_known: true, last_used: 9, days_since_use: 2, unused: false },
    { id: 'c', enabled: false, tokens_always: 0, tokens_if_enabled: 70, usage_known: true, last_used: null, unused: true },
    { id: 'd', enabled: true, tokens_always: 50, usage_known: true, last_used: null, unused: false },
  ],
}

test('orden por coste y desempate por id', () => {
  assert.deepEqual(viewRows(rep).map((r) => r.id), ['a', 'b', 'd', 'c'])
})
test('solo sin uso: usa los datos medidos, nunca adivina', () => {
  assert.deepEqual(viewRows(rep, { onlyUnused: true }).map((r) => r.id), ['b', 'c'])
  assert.equal(usageState({ usage_known: false, last_used: null, unused: null }), 'unknown')
  assert.equal(usageState(rep.plugins[3]), 'never')
  assert.equal(usageState(rep.plugins[1]), 'recent')
})
test('ahorro = suma de lo activo', () => {
  assert.equal(savings(viewRows(rep, { onlyUnused: true })), 50)
})
test('formato y días', () => {
  assert.equal(fmtTokens(null), '—')
  assert.equal(fmtTokens(15234), '15.2k')
  assert.equal(daysAgo(null), null)
  assert.equal(daysAgo(0, 86400 * 3), null)
  assert.equal(daysAgo(86400, 86400 * 3), 2)
})
test('claves pmn.ins_* idénticas en los 6 idiomas y sin vacías (salvo ago en en/zh)', () => {
  const sets = {}
  for (const l of ['es', 'en', 'ca', 'de', 'fr', 'zh']) {
    const src = readFileSync(new URL(`../src/i18n/pmn/${l}.js`, import.meta.url), 'utf8')
    sets[l] = [...src.matchAll(/'(pmn\.ins_[a-z_]+)':\s*("(?:[^"\\]|\\.)*")/g)].map((m) => [m[1], JSON.parse(m[2])])
    assert.equal(new Set(sets[l].map((x) => x[0])).size, sets[l].length, `duplicadas en ${l}`)
  }
  const ref = sets.es.map((x) => x[0]).sort()
  for (const l of Object.keys(sets)) {
    assert.deepEqual(sets[l].map((x) => x[0]).sort(), ref, l)
    for (const [k, v] of sets[l]) if (!v) assert.ok(k === 'pmn.ins_ago' && ['en', 'zh'].includes(l), `${l}:${k}`)
  }
})
