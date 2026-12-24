import test from 'node:test'
import assert from 'node:assert/strict'
import { planSync, cacheSlice, createChatSyncer } from '../src/services/chatsync.js'
import { windowStart, expandAnchor, indexById, WINDOW_SIZE } from '../src/services/msgwindow.js'
import { makeKeyedDebounce } from '../src/services/coalesce.js'
import { pollDelayMs, webRetryDelay, authHeaders } from '../src/services/sse.js'

const conv = (id, n = 1) => ({ id, title: id, messages: Array.from({ length: n }, (_, i) => ({ id: id + i, role: 'user', content: 'x' })) })
const ok = { ok: true, status: 200 }

test('planSync: solo cambiadas/nuevas y solo borra lo ya sincronizado', () => {
  const a = conv('a'), b = conv('b'), synced = new Map([['a', a], ['z', conv('z')]])
  const p = planSync([a, b], synced)
  assert.deepEqual(p.upserts.map(c => c.id), ['b'])
  assert.deepEqual(p.deletes, ['z'])
  assert.deepEqual(planSync([a, { ...b, incognito: true }], synced).upserts, [])
})

test('syncer: lista corta sin sincronizar NO borra nada; PUT por conversación cambiada; DELETE explícito', async () => {
  const calls = []
  const s = createChatSyncer({ fetchFn: async (u, o) => { calls.push([o.method, u]); return ok }, retryMs: 0 })
  const a = conv('a'), b = conv('b')
  await s.push([a, b])
  assert.deepEqual(calls, [['PUT', '/api/chats/a'], ['PUT', '/api/chats/b']])
  calls.length = 0
  const a2 = { ...a, title: 'nuevo' }
  await s.push([a2, b])
  assert.deepEqual(calls, [['PUT', '/api/chats/a']])
  calls.length = 0
  await s.push([a2])
  assert.deepEqual(calls, [['DELETE', '/api/chats/b']])
  const fresh = createChatSyncer({ fetchFn: async (u, o) => { calls.push([o.method, u]); return ok }, retryMs: 0 })
  calls.length = 0
  await fresh.push([conv('solo')])
  assert.ok(calls.every(c => c[0] === 'PUT'))
})

test('syncer: un fallo no marca como guardada y se reintenta; markSynced evita reenviar', async () => {
  let fail = true; const calls = []
  const s = createChatSyncer({ fetchFn: async (u, o) => { calls.push(o.method); if (fail) throw new TypeError('x'); return ok }, retryMs: 0 })
  const a = conv('a')
  await s.push([a]); assert.equal(s.failedCount(), 1); assert.equal(s.syncedCount(), 0)
  fail = false; await s.push([a]); assert.equal(s.syncedCount(), 1)
  const t2 = createChatSyncer({ fetchFn: async () => { throw new Error('no debe llamarse') }, retryMs: 0 })
  t2.markSynced([a]); await t2.push([a]); assert.equal(t2.failedCount(), 0)
})

test('cacheSlice respeta bytes y número, conserva el orden y devuelve JSON válido', () => {
  const cs = [conv('a', 50), conv('b', 50), conv('c', 50)]
  const one = JSON.stringify(cs[0]).length
  const j = JSON.parse(cacheSlice(cs, one * 2 + 10))
  assert.deepEqual(j.map(c => c.id), ['a', 'b'])
  assert.equal(JSON.parse(cacheSlice(cs, 1e9, 1)).length, 1)
  assert.deepEqual(JSON.parse(cacheSlice([], 100)), [])
})

test('msgwindow: chats cortos se pintan enteros; largos, solo la cola con ancla estable al crecer', () => {
  const mk = (n) => Array.from({ length: n }, (_, i) => ({ id: 'm' + i }))
  assert.equal(windowStart(mk(100), null).start, 0)
  const m = mk(1000)
  const w = windowStart(m, null)
  assert.equal(w.start, 1000 - WINDOW_SIZE)
  const m2 = mk(1003)
  assert.equal(windowStart(m2, w.firstId).start, w.start)            // llegan mensajes: el inicio no se mueve
  const ex = expandAnchor(m2, w.start)
  assert.equal(windowStart(m2, ex).start, w.start - 200)
  assert.equal(expandAnchor(m2, 100), null)                           // quedan <200 ocultos: todo
  assert.equal(indexById(m).get('m999'), 999)
})

test('debounce por clave: ráfaga = 1 envío con el último valor; flushAll envía lo pendiente', () => {
  let id = 0; const q = new Map(), got = []
  const d = makeKeyedDebounce((k, v) => got.push([k, v]), 300, { setT: (f) => { q.set(++id, f); return id }, clearT: (i) => q.delete(i) })
  for (let i = 0; i < 50; i++) d.push('temp', i)
  d.push('otro', 'x')
  assert.equal(q.size, 2)
  ;[...q.values()].forEach(f => f())
  assert.deepEqual(got, [['temp', 49], ['otro', 'x']])
  d.push('k', 1); d.flushAll(); assert.deepEqual(got.at(-1), ['k', 1]); assert.equal(d.pending(), 0)
})

test('sondeo adaptativo: rápido al inicio/con datos, se relaja sin novedades, lento oculto', () => {
  assert.equal(pollDelayMs({ gotText: false, idleMs: 0 }), 100)
  assert.equal(pollDelayMs({ gotText: false, idleMs: 5000 }), 250)
  assert.equal(pollDelayMs({ gotText: true, idleMs: 100 }), 90)
  assert.equal(pollDelayMs({ gotText: true, idleMs: 6000 }), 250)
  assert.equal(pollDelayMs({ gotText: true, idleMs: 60000 }), 500)
  assert.equal(pollDelayMs({ gotText: true, idleMs: 0, hidden: true }), 1000)
})

test('reconexión web: solo fallos de conexión previos a la respuesta, 2 reintentos', () => {
  assert.equal(webRetryDelay(new TypeError('Load failed'), 0), 500)
  assert.equal(webRetryDelay(new TypeError('x'), 1), 1500)
  assert.equal(webRetryDelay(new TypeError('x'), 2), null)
  assert.equal(webRetryDelay(new Error('otro'), 0), null)
})

test('authHeaders usa el store de sesión (no lectura a mano)', () => {
  assert.equal(authHeaders(() => ({ token: 'T' })).Authorization, 'Bearer T')
  assert.equal(authHeaders(() => null).Authorization, undefined)
})

// ── 3-dic R2: carrera de hidratación (fusión por id, retención del guardado, borrados explícitos) ──────────────────────────────
import { mergeConversations, planSync as planSync2, createChatSyncer as mk2 } from '../src/services/chatsync.js'

test('mergeConversations: no reemplaza; conserva lo solo-local y gana el más reciente', () => {
  const rem = [{ id: 'a', updatedAt: '2026-01-01T00:00:00Z' }, { id: 'b', updatedAt: '2026-01-05T00:00:00Z' }]
  const loc = [{ id: 'a', updatedAt: '2026-01-03T00:00:00Z' }, { id: 'b', updatedAt: '2026-01-01T00:00:00Z' }, { id: 'n', updatedAt: '2026-01-06T00:00:00Z' }]
  const { merged, fromRemote } = mergeConversations(loc, rem)
  assert.deepEqual(merged.map(c => c.id), ['n', 'a', 'b'])
  assert.equal(merged.find(c => c.id === 'a'), loc[0])            // local más nueva
  assert.equal(merged.find(c => c.id === 'b'), rem[1])            // backend más nueva
  assert.deepEqual(fromRemote.map(c => c.id), ['b'])             // solo lo que viene del backend se marca como sincronizado
})

test('syncer con hold: no envía ni borra nada hasta release; el borrado explícito llega aunque no constara sincronizado', async () => {
  const calls = []
  const s = mk2({ fetchFn: async (u, o) => { calls.push([o.method, u]); return { ok: true } }, retryMs: 0 })
  s.hold()
  s.push([{ id: 'x' }])
  await s.idle()
  assert.equal(calls.length, 0)
  s.forget('viejo')
  s.release(); await s.idle()
  assert.deepEqual(calls.map(c => c.join(' ')).sort(), ['DELETE /api/chats/viejo', 'PUT /api/chats/x'])
})

test('planSync: lo que falta en la lista pero no estaba sincronizado no se borra salvo borrado explícito', () => {
  const synced = new Map()
  assert.deepEqual(planSync2([{ id: 'a' }], synced).deletes, [])
  assert.deepEqual(planSync2([{ id: 'a' }], synced, new Set(['z'])).deletes, ['z'])
  assert.deepEqual(planSync2([{ id: 'z' }], synced, new Set(['z'])).deletes, [])   // si vuelve a estar en la lista, no se borra
})

// ── 4-dic R2-D: hidratación perezosa (resúmenes `_stub`), ErrorBoundary por zona, pollWhileVisible, caché LRU de markdown ──────────
import { toStub, isStub } from '../src/services/chatsync.js'
import { pollWhileVisible } from '../src/services/poll.js'
import fs from 'node:fs'

test('toStub: marca los resúmenes del backend; los completos (backend antiguo) pasan tal cual', () => {
  const s = toStub({ id: 'a', title: 'T', summary: true, messages: [], messageCount: 7, kind: 'code' })
  assert.equal(isStub(s), true); assert.equal(s.summary, undefined); assert.equal(s.messageCount, 7); assert.equal(s.kind, 'code')
  const full = { id: 'b', messages: [{ id: 'm' }] }
  assert.equal(toStub(full), full); assert.equal(isStub(full), false)
})

test('planSync: un resumen NUNCA se envía (vaciaría la conversación) pero sí cuenta para no borrarla', () => {
  const stub = { id: 'a', _stub: true, messages: [] }, real = { id: 'b', messages: [{ id: 'm' }] }
  const synced = new Map([['a', stub]])
  const p = planSync2([stub, real], synced)
  assert.deepEqual(p.upserts.map(c => c.id), ['b']); assert.deepEqual(p.deletes, [])
  assert.deepEqual(planSync2([{ ...stub, title: 'cambiado' }], synced).upserts, [])      // ni modificado
})

test('mergeConversations con resúmenes: lo local completo gana si no es más viejo; si el backend es más nuevo, el resumen', () => {
  const loc = [{ id: 'a', updatedAt: '2026-01-03T00:00:00Z', messages: [{ id: 'm' }] }, { id: 'b', updatedAt: '2026-01-01T00:00:00Z', messages: [{ id: 'm' }] }, { id: 'c', updatedAt: '2026-01-02T00:00:00Z', messages: [{ id: 'm' }] }]
  const rem = [{ id: 'a', updatedAt: '2026-01-03T00:00:00Z', _stub: true, messages: [] },     // empate: local
               { id: 'b', updatedAt: '2026-01-09T00:00:00Z', _stub: true, messages: [] },     // backend más nuevo: resumen
               { id: 'd', updatedAt: '2026-01-02T00:00:00Z', _stub: true, messages: [] }]     // solo remoto: resumen
  const { merged, fromRemote } = mergeConversations(loc, rem)
  assert.equal(merged.find(c => c.id === 'a'), loc[0])
  assert.equal(isStub(merged.find(c => c.id === 'b')), true)
  assert.equal(isStub(merged.find(c => c.id === 'd')), true)
  assert.equal(merged.find(c => c.id === 'c'), loc[2])
  assert.deepEqual(fromRemote.map(c => c.id).sort(), ['b', 'd'])
})

test('cacheSlice no guarda resúmenes', () => {
  const out = JSON.parse(cacheSlice([{ id: 'a', _stub: true, messages: [] }, { id: 'b', messages: [] }], 1e6))
  assert.deepEqual(out.map(c => c.id), ['b'])
})

test('hidratar → abrir: el resumen se completa y se marca sincronizado sin reenviarlo; lo hold/release y reintentos siguen igual', async () => {
  const calls = []
  const s = mk2({ fetchFn: async (u, o) => { calls.push([o.method, u]); return { ok: true } }, retryMs: 0 })
  s.hold()
  const stub = { id: 'a', _stub: true, messages: [] }
  s.markSynced([stub])
  s.push([stub])
  s.release(); await s.idle()
  assert.equal(calls.length, 0)                                    // el resumen no sube
  const full = { id: 'a', messages: [{ id: 'm' }] }
  s.markSynced([full]); s.push([full]); await s.idle()
  assert.equal(calls.length, 0)                                    // la completa recién leída tampoco (ya sincronizada)
  s.push([{ ...full, title: 'x' }]); await s.idle()
  assert.deepEqual(calls.map(c => c.join(' ')), ['PUT /api/chats/a'])
})

test('chat.js: hidratación pide resúmenes y la conversación se carga al abrirla; settings excluye los chats', () => {
  const c = fs.readFileSync(new URL('../src/stores/chat.js', import.meta.url), 'utf8')
  assert.match(c, /\?summary=1/); assert.match(c, /\/api\/chats\/\$\{encodeURIComponent\(id\)\}/); assert.match(c, /export function ensureFull/)
  assert.match(fs.readFileSync(new URL('../src/stores/settings.js', import.meta.url), 'utf8'), /\/api\/uistate\?exclude_chats=1/)
})

test('App.jsx: cada zona raíz (login, barras, panel lateral, dock, diálogos, ajustes) tiene su ErrorBoundary', () => {
  const a = fs.readFileSync(new URL('../src/App.jsx', import.meta.url), 'utf8')
  for (const n of ['start', 'titlebar', 'login', 'sidebar', 'topbar', 'sidepanel', 'dock', 'convert', 'importwizard', 'filepreview', 'overview', 'palette', 'settings'])
    assert.match(a, new RegExp(`<ErrorBoundary name="${n}">`), n)
})

test('pollWhileVisible: pausa con la ventana oculta, no apila y reanuda al volver', async () => {
  const listeners = {}, doc = { hidden: false, addEventListener: (e, f) => { listeners[e] = f }, removeEventListener: (e) => { delete listeners[e] } }
  let tick, n = 0, cleared = false, resolve
  const stop = pollWhileVisible(() => { n++; return new Promise(r => { resolve = r }) }, 1000, { doc, setI: (f) => { tick = f; return 1 }, clearI: () => { cleared = true } })
  tick(); assert.equal(n, 1)
  tick(); assert.equal(n, 1)                                       // la anterior sigue en curso
  resolve(); await Promise.resolve(); await Promise.resolve()
  doc.hidden = true; tick(); assert.equal(n, 1)                    // oculta: nada
  doc.hidden = false; listeners.visibilitychange(); assert.equal(n, 2)   // al volver: lectura inmediata
  stop(); assert.equal(cleared, true); assert.equal(listeners.visibilitychange, undefined)
})

test('syncer: un drenaje sin nada que enviar no deja el guardado bloqueado', async () => {
  const calls = []
  const s = mk2({ fetchFn: async (u, o) => { calls.push(o.method); return { ok: true } }, retryMs: 0 })
  s.markSynced([{ id: 'a' }])
  const a = { id: 'a' }; s.markSynced([a])
  s.push([a]); await s.idle()                                      // nada que hacer
  s.push([{ id: 'a', t: 1 }]); await s.idle()                      // antes: no se enviaba nunca
  assert.deepEqual(calls, ['PUT'])
})

test('markdown.js: caché LRU acotada de renderMarkdown; clientlog no mide memoria con la ventana oculta', () => {
  const m = fs.readFileSync(new URL('../src/services/markdown.js', import.meta.url), 'utf8')
  assert.match(m, /MD_CACHE_MAX = 200/); assert.match(m, /MD_CACHE\.delete\(MD_CACHE\.keys\(\)\.next\(\)\.value\)/)
  assert.match(fs.readFileSync(new URL('../src/services/clientlog.js', import.meta.url), 'utf8'), /if \(document\.hidden\) return; const m = performance\.memory/)
})
