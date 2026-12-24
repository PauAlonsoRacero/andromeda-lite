import test from 'node:test'
import assert from 'node:assert/strict'
import { packLocale, unpackLocale } from '../locale-bundle.mjs'

test('producción comparte claves y conserva todos los textos de los seis idiomas',async () => {
  let shared
  for (const id of ['es','ca','en','fr','de','zh']) {
    const dict = (await import('../src/i18n/'+id+'.js')).default
    const { names, values } = packLocale(dict)
    shared ??= names
    assert.deepEqual(names, shared)
    assert.deepEqual(unpackLocale(shared, values),dict)
  }
  assert.throws(()=>packLocale({'a.b':'x\u001fy'}))
  assert.throws(()=>unpackLocale(shared, 'corto'))
})
