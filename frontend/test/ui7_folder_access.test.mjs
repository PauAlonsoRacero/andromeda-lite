import test from 'node:test'
import assert from 'node:assert/strict'
import { detectLocalPaths, covered, folderOf, attach, attachedFor, detach, grant, jobOptions } from '../src/services/folderAccess.js'

const mem = () => { const m = new Map(); return { getItem: k => m.get(k) ?? null, setItem: (k, v) => m.set(k, v) } }

test('detecta la ruta local del mensaje del diagnóstico 9 y no las URL', () => {
  const p = detectLocalPaths('no, tienes que mirar como está hecha esta app que está en esta carpeta en local: /Users/ana/Downloads/andromeda-lite-1.2-beta-c3-claude-18dic.')
  assert.deepEqual(p, ['/Users/ana/Downloads/andromeda-lite-1.2-beta-c3-claude-18dic'])
  assert.deepEqual(detectLocalPaths('mira https://example.com/Users/x y /api/files/raw'), [])
  assert.deepEqual(detectLocalPaths('en C:\\Proyectos\\mi-app por favor'), ['C:\\Proyectos\\mi-app'])
  assert.deepEqual(detectLocalPaths('~/Documents/app'), ['~/Documents/app'])
})

test('un archivo concede su carpeta; una carpeta se concede tal cual', () => {
  assert.equal(folderOf('/Users/a/app/main.py'), '/Users/a/app')
  assert.equal(folderOf('/Users/a/andromeda-lite-1.2'), '/Users/a/andromeda-lite-1.2')
  assert.equal(folderOf('/Users/a/.config'), '/Users/a/.config')
})

test('la conversación recuerda su carpeta (salvo incógnito) y la ruta cubierta no vuelve a pedir acceso', () => {
  const s = mem()
  attach('c1', { id: 'f1', path: '/Users/a/app' }, { storage: s })
  assert.equal(attachedFor('c1', s).id, 'f1')
  assert.ok(covered('/Users/a/app/src/x.js', [attachedFor('c1', s)]))
  assert.ok(!covered('/Users/a/app2', [attachedFor('c1', s)]))
  attach('c2', { id: 'f2', path: '/x' }, { storage: s, incognito: true })
  assert.equal(attachedFor('c2', s), null)
  detach('c1', s); assert.equal(attachedFor('c1', s), null)
})

test('conceder registra la carpeta y el trabajo va con permiso «preguntar»', async () => {
  const calls = []
  const r = await grant('/Users/a/app/main.py', async (u, b) => { calls.push([u, b]); return { id: 'f9', path: b.path } })
  assert.deepEqual(calls, [['/api/code/folders', { path: '/Users/a/app' }]])
  assert.equal(r.ok, true); assert.equal(r.folder.name, 'app')
  assert.deepEqual(jobOptions(r.folder), { folder_id: 'f9', permission_mode: 'ask', mode: 'act' })
  const bad = await grant('/nope', async () => { throw { response: { data: { detail: 'la carpeta no existe' } } } })
  assert.deepEqual(bad, { ok: false, error: 'la carpeta no existe' })
})
