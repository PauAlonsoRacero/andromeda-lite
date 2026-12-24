import test from 'node:test'
import assert from 'node:assert/strict'
import { publicCause } from '../src/services/statecause.js'

test('la causa pública no enseña rutas, trazas ni excepciones', () => {
  const x = publicCause('ValueError: no se pudo leer /Users/pau/Andromeda/data/secreto.json\nTraceback (most recent call last):\n  File "x.py"')
  assert.ok(!x.includes('/Users') && !x.includes('Traceback') && !x.includes('ValueError'), x)
  assert.ok(x.startsWith('no se pudo leer'))
})
test('textos largos se recortan y vacío da cadena vacía', () => {
  assert.equal(publicCause(null), '')
  assert.ok(publicCause('a'.repeat(500)).length <= 180)
})
