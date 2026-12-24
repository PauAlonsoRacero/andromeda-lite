import test from 'node:test'
import assert from 'node:assert/strict'
import { commitTitle, MAX_TITLE } from '../src/services/titleEdit.js'

test('commitTitle recorta y normaliza espacios', () => assert.equal(commitTitle('  Mi   chat\n nuevo ', 'x'), 'Mi chat nuevo'))
test('vacío o igual → null (no se guarda)', () => { assert.equal(commitTitle('   ', 'x'), null); assert.equal(commitTitle('x', 'x'), null); assert.equal(commitTitle(undefined, 'x'), null) })
test('limita la longitud', () => assert.equal(commitTitle('a'.repeat(500), 'x').length, MAX_TITLE))
