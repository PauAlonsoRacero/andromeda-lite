import test from 'node:test'
import assert from 'node:assert/strict'
import { imageFileName } from '../src/services/exportimage.js'

test('nombre de archivo seguro: sin acentos ni símbolos, con fecha', () => {
  const d = new Date('2026-10-20T10:00:00Z')
  assert.equal(imageFileName('Latencia p95 (ms)', d), 'andromeda-latencia-p95-ms-2026-10-20.png')
  assert.equal(imageFileName('¿Cómo va?', d), 'andromeda-como-va-2026-10-20.png')
  assert.equal(imageFileName('', d), 'andromeda-widget-2026-10-20.png')
  assert.equal(imageFileName('///', d), 'andromeda-widget-2026-10-20.png')
  assert.ok(imageFileName('x'.repeat(200), d).length < 70)
})
