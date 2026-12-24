// Cada ajuste guardado: se cambia, llega a localStorage y al backend, y al arrancar vuelve lo que hay en disco.
// La lista sale del propio código, así que un ajuste nuevo entra solo en la prueba.
import { test, mock } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const src = readFileSync(new URL('../src/stores/settings.js', import.meta.url), 'utf8')
const decl = [...src.matchAll(/export const \[(\w+),\s*(\w+)\]\s*=\s*persisted\('(\w+)'/g)].map(([, get, set, key]) => ({ get, set, key }))

const disco = {}, envios = [], local = new Map()
globalThis.localStorage = { getItem: k => local.get(k) ?? null, setItem: (k, v) => local.set(k, String(v)), removeItem: k => local.delete(k) }
globalThis.fetch = async (url, o = {}) => {
  if (o.method === 'PUT') { envios.push([decodeURIComponent(url.split('/').pop()), JSON.parse(o.body).value]); return { ok: true } }
  return { ok: true, json: async () => ({ state: disco }) }
}
mock.timers.enable({ apis: ['setTimeout'] })
const S = await import('../src/stores/settings.js')

const otro = v => typeof v === 'boolean' ? !v : typeof v === 'number' ? v + 1 : typeof v === 'string' ? v + 'x' : Array.isArray(v) ? [...v, 'x'] : { ...v, x: 1 }

test('todos los ajustes guardados se declaran con su lectura y su escritura', () => {
  assert.equal(decl.length, [...src.matchAll(/= persisted\(/g)].length)
  assert.equal(new Set(decl.map(d => d.key)).size, decl.length)
})

for (const { get, set, key } of decl) {
  test(`${key}: se guarda, se envía al disco y se recupera al arrancar`, async () => {
    const inicial = S[get](), nuevo = otro(inicial)
    envios.length = 0
    S[set](nuevo)
    assert.deepEqual(S[get](), nuevo)
    assert.deepEqual(JSON.parse(local.get(key)), nuevo)
    mock.timers.tick(1000)
    assert.deepEqual(envios, [[key, nuevo]])
    disco[key] = inicial ?? 'x'
    await S.hydrateFromBackend()
    assert.deepEqual(S[get](), disco[key])
    assert.deepEqual(JSON.parse(local.get(key)), disco[key])
    mock.timers.tick(1000)
    assert.equal(envios.length, 1, 'lo que viene del disco no se vuelve a enviar')
    delete disco[key]
  })
}
