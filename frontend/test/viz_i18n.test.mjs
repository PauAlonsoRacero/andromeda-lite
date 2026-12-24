import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'

const src = new URL('../src/', import.meta.url)
const dic = {}
for (const l of ['es', 'en', 'ca', 'de', 'fr', 'zh']) dic[l] = (await import(new URL(`i18n/viz/${l}.js`, src))).default

test('mismas claves y mismos huecos en los 6 idiomas', () => {
  const huecos = (s) => (s.match(/\{\w+\}/g) || []).sort()
  for (const l in dic) {
    assert.deepEqual(Object.keys(dic[l]).sort(), Object.keys(dic.es).sort(), l)
    for (const k in dic.es) { assert.ok(dic[l][k].trim(), `${l} ${k}`); assert.deepEqual(huecos(dic[l][k]), huecos(dic.es[k]), `${l} ${k}`) }
  }
})

test('toda clave que usan los componentes y los conceptos existe', async () => {
  const texto = [...readdirSync(new URL('components/viz/', src)).map(f => 'components/viz/' + f), 'components/ChartBlock.jsx'].map(f => readFileSync(new URL(f, src), 'utf8')).join('\n')
  const usadas = [...texto.matchAll(/'(viz\.\w+)'/g)].map(m => m[1]).filter(k => !k.endsWith('_'))
  const { CONCEPTS } = await import(new URL('viz/concepts.js', src))
  for (const c of Object.values(CONCEPTS)) usadas.push(c.title, ...c.params.map(p => p.label))
  assert.deepEqual([...new Set(usadas)].filter(k => !(k in dic.es)), [])
})
