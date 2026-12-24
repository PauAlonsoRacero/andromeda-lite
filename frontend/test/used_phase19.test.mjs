// Fase 19 — «Usado en esta sesión»: filas completas desde eventos + metadatos de los mensajes.
import test from 'node:test'
import assert from 'node:assert/strict'
import { deriveUsed, mergeUsedFromMessages } from '../src/services/progress.js'

const ev = (seq, type, payload) => ({ seq, ts: seq, type, payload })

test('memoria: leída y actualizada, con estado', () => {
  const r = deriveUsed([ev(1, 'memory_inject', { title: 'tu/preferencias', state: 'read' }), ev(2, 'memory_inject', { title: 'tu/preferencias', state: 'updated' }),
    ev(3, 'memory_inject', { title: 'tu/proyectos' })])
  assert.equal(r.memory.count, 2)
  assert.equal(r.memory.items.find(i => i.key === 'tu/preferencias').state, 'updated')
  assert.equal(r.memory.items.find(i => i.key === 'tu/proyectos').state, 'read')
})

test('carpetas: agrupa archivos leídos y escritos por carpeta', () => {
  const r = deriveUsed([ev(1, 'file_read', { path: '/p/a/x.py' }), ev(2, 'file_read', { path: '/p/a/y.py' }), ev(3, 'file_write', { path: '/p/b/z.md' })])
  assert.equal(r.folders.count, 2)
  assert.equal(r.folders.files, 3)
  const a = r.folders.items.find(g => g.dir === '/p/a')
  assert.deepEqual(a.files.map(f => f.name).sort(), ['x.py', 'y.py'])
  assert.equal(r.folders.items.find(g => g.dir === '/p/b').files[0].written, true)
})

const msg = (md) => ({ role: 'assistant', metadata: md })

test('metadatos del chat: web con títulos, búsquedas, memoria, documentos y skill', () => {
  const base = deriveUsed([])
  const r = mergeUsedFromMessages(base, [
    { role: 'user' },
    msg({ web_sources: [{ url: 'https://www.a.com/1', title: 'Uno' }, { url: 'https://b.org/2', title: 'Dos' }], web_search: true, memories_used: 2, memory_profile: true, rag_sources: ['doc1'], skill_used: 'code-review' }),
    msg({ web_sources: [{ url: 'https://www.a.com/1', title: 'Uno' }, { url: 'https://a.com/3' }] }),
  ])
  assert.equal(r.web.sources, 3)                    // la URL repetida no cuenta dos veces
  assert.equal(r.web.domains, 2)
  assert.equal(r.web.searchCount, 2)
  assert.equal(r.web.items.find(g => g.domain === 'a.com').titles['https://www.a.com/1'], 'Uno')
  assert.equal(r.memory.count, 2)                   // perfil + recuerdos
  assert.ok(r.memory.items.some(i => i.kind === 'recalls' && i.n === 2))
  assert.equal(r.docs.count, 1)
  assert.equal(r.skills.items[0].name, 'code-review')
})

test('idempotente y sin romper el estado de memoria "actualizada" de los eventos', () => {
  const base = deriveUsed([ev(1, 'memory_inject', { title: 'tu/x', state: 'updated' })])
  const m = [msg({ memories_used: 1 })]
  const a = mergeUsedFromMessages(base, m), b = mergeUsedFromMessages(a, m)
  assert.equal(a.memory.items.find(i => i.key === 'tu/x').state, 'updated')
  assert.equal(b.memory.count, a.memory.count)
})

test('mensajes en streaming o de usuario no cuentan; sin datos no hay filas', () => {
  const r = mergeUsedFromMessages(deriveUsed([]), [{ role: 'user', metadata: { web_search: true } }, { role: 'assistant', streaming: true, metadata: { web_search: true } }])
  assert.equal(r.web.count, 0); assert.equal(r.web.searchCount, 0); assert.equal(r.memory.count, 0); assert.equal(r.docs.count, 0)
})

test('historial de memoria acotado y sin el texto guardado', () => {
  const events = Array.from({length:52}, (_,i) => ev(i+1, 'memory_inject', {
    title:'perfil', name:i===51?'memory_forget':'memory_write', state:i===51?'forgotten':'updated', line:'privado'
  }))
  const item = deriveUsed(events).memory.items[0]
  assert.equal(item.total, 52)
  assert.equal(item.history.length, 50)
  assert.deepEqual(item.history.at(-1), { seq:52, action:'forget' })
  assert.equal(item.history[0].action, 'write')
  assert.ok(!JSON.stringify(item).includes('privado'))
})
