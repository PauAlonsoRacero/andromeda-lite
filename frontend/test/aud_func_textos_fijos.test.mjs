// Auditoría funcional 1.2: ningún diálogo nativo ni aria-label con texto fijo (siempre t()), para que los 6 idiomas lo cubran.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'

const dir = new URL('../src/components/', import.meta.url)
const archivos = readdirSync(dir).filter(f => f.endsWith('.jsx'))

test('alert/confirm/prompt no reciben literales de texto', () => {
  const malos = []
  for (const f of archivos) {
    const s = readFileSync(new URL(f, dir), 'utf8')
    for (const m of s.matchAll(/(?<![\w.])(?:window\.)?(alert|confirm|prompt)\(\s*(['"`])(?!\$\{)([^'"`]{4,})/g)) malos.push(`${f}: ${m[1]}(${m[3].slice(0, 40)}…)`)
  }
  assert.deepEqual(malos, [])
})

test('aria-label de cerrar/info no es un literal suelto', () => {
  const malos = []
  for (const f of archivos) {
    const s = readFileSync(new URL(f, dir), 'utf8')
    for (const m of s.matchAll(/aria-label="(close|cerrar|info|Cerrar)"/g)) malos.push(`${f}: ${m[0]}`)
  }
  assert.deepEqual(malos, [])
})

import { escapeOverlay } from '../src/services/focustrap.js'
test('Escape cierra un diálogo dentro de .sheet-overlay y respeta a quien ya lo gestionó', () => {
  const ov = { classList: { contains: c => c === 'sheet-overlay' } }
  const modal = { parentElement: ov }
  assert.equal(escapeOverlay({ key: 'Escape', defaultPrevented: false }, modal), ov)
  assert.equal(escapeOverlay({ key: 'Escape', defaultPrevented: true }, modal), null)
  assert.equal(escapeOverlay({ key: 'Enter', defaultPrevented: false }, modal), null)
  assert.equal(escapeOverlay({ key: 'Escape', defaultPrevented: false }, { parentElement: { classList: { contains: () => false } } }), null)
  assert.equal(escapeOverlay({ key: 'Escape' }, null), null)
})
