// F78 — todos los idiomas tienen exactamente las mismas claves y los mismos marcadores {x}.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'

import { i18nText } from './_i18n_text.mjs'
const src = i18nText()                                      // VIS-11: textos en src/i18n/<idioma>.js
const IDS = [...src.matchAll(/\{ id: '(\w+)', label:/g)].map(m => m[1])

function bloque(id) {
  const ini = src.indexOf(`\n  ${id}: {`)
  assert.ok(ini > 0, `falta el bloque ${id}`)
  const resto = src.slice(ini + 7)
  const fin = resto.search(/\n  \w\w: \{|\n\}\n/)
  return new Function('return ' + resto.slice(0, fin).trim().replace(/,\s*$/, ''))()
}
const D = Object.fromEntries(IDS.map(id => [id, bloque(id)]))
const marcadores = (s) => (s.match(/\{[a-zA-Z_0-9]+\}/g) || []).sort().join(',')

test('LANGS incluye catalán y los seis idiomas tienen bloque', () => {
  assert.deepEqual([...IDS].sort(), ['ca', 'de', 'en', 'es', 'fr', 'zh'])
})

test('mismas claves en todos los idiomas', () => {
  const es = Object.keys(D.es)
  assert.ok(es.length > 1600)
  for (const id of IDS) {
    const k = new Set(Object.keys(D[id]))
    assert.deepEqual(es.filter(x => !k.has(x)), [], `${id}: faltan claves`)
    assert.deepEqual([...k].filter(x => !(x in D.es)), [], `${id}: claves de más`)
  }
})

test('ningún valor vacío y mismos marcadores {x} que el español', () => {
  for (const id of IDS) {
    for (const [k, v] of Object.entries(D[id])) {
      assert.equal(typeof v, 'string', `${id}.${k}`)
      assert.ok(v.trim().length > 0, `${id}.${k} vacío`)
      assert.equal(marcadores(v), marcadores(D.es[k]), `${id}.${k}: marcadores distintos`)
    }
  }
})

test('el catalán está realmente traducido (no es copia del español)', () => {
  const claves = Object.keys(D.es)
  const iguales = claves.filter(k => D.ca[k] === D.es[k] && D.es[k].length > 12)
  assert.ok(iguales.length / claves.length < 0.03, `${iguales.length} cadenas largas idénticas al español`)
})
