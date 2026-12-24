// UX-010 (cola sobre el compositor: editar, enviar ahora, FIFO persistente por conversación, nada en incógnito),
// UX-001 (ruta con elipsis central), UX-013 (navegación de Ajustes agrupada), UX-002 (un solo terminal), UX-003 (semáforos).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, existsSync } from 'node:fs'
import { enqueue, dequeue, editQueued, takeQueued, saveQueue, loadQueue } from '../src/services/composer.js'
import { middleEllipsis } from '../src/services/stepgroups.js'

const src = (p) => readFileSync(new URL(`../src/${p}`, import.meta.url), 'utf8')
const memoria = () => { const m = new Map(); return { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, v), removeItem: (k) => m.delete(k), m } }

test('UX-010: tres mensajes en cola salen en orden; editar y «enviar ahora» conservan el resto', () => {
  let q = []
  for (const x of ['uno', 'dos', 'tres']) q = enqueue(q, x).queue
  q = editQueued(q, 1, 'dos bis')
  assert.deepEqual(q, ['uno', 'dos bis', 'tres'])
  const ya = takeQueued(q, 2)
  assert.equal(ya.next, 'tres'); assert.deepEqual(ya.queue, ['uno', 'dos bis'])
  assert.deepEqual(editQueued(q, 0, '  '), ['dos bis', 'tres'], 'vaciar el texto lo quita')
  const orden = []; let r = { queue: q }
  while (r.queue.length) { r = dequeue(r.queue); orden.push(r.next) }
  assert.deepEqual(orden, ['uno', 'dos bis', 'tres'])
})

test('UX-010: la cola persiste por conversación y en incógnito no se guarda', () => {
  const st = memoria()
  assert.ok(saveQueue('c1', ['a', 'b'], { store: st }))
  assert.deepEqual(loadQueue('c1', { store: st }), ['a', 'b'])
  assert.deepEqual(loadQueue('c2', { store: st }), [])
  assert.equal(saveQueue('c3', ['x'], { store: st, incognito: true }), false)
  assert.equal(st.m.has('andromeda_queue_c3'), false)
  assert.deepEqual(loadQueue('c1', { store: st, incognito: true }), [])
  saveQueue('c1', [], { store: st })
  assert.equal(st.m.has('andromeda_queue_c1'), false, 'cola vacía (p. ej. al cancelar) = se borra')
})

test('UX-010: el chat muestra la cola encima del compositor con editar, enviar ahora y quitar; solo texto', () => {
  const c = src('components/Chat.jsx')
  assert.match(c, /data-testid="message-queue"/)
  assert.match(c, /sendQueuedNow\(i\(\)\)/)
  assert.match(c, /saveQueue\(conv, queue\(\), \{ incognito/)
  const i0 = c.indexOf('data-testid="message-queue"'), cola = c.slice(i0, c.indexOf('<Show when={files().length > 0}>', i0))
  assert.doesNotMatch(cola, /files\(\)/, 'los adjuntos no aparecen como elementos de la cola')
})

test('UX-001: ruta con elipsis central y sin HOME', () => {
  assert.equal(middleEllipsis('/Users/pau/a/b'), '~/a/b')
  const r = middleEllipsis('/Users/pau/Downloads/andromeda-lite-1.2-beta/frontend/src/components', 30)
  assert.equal(r.length, 30); assert.ok(r.startsWith('~/Down') && r.endsWith('/components') && r.includes('…'))
})

// UX-013 (Ajustes en 9 grupos) se revirtió el 20-nov a petición de Pau: prefiere la Configuración anterior.

test('UX-002: Code usa el terminal interactivo; el no interactivo desaparece', () => {
  assert.match(src('components/CodePanel.jsx'), /<TerminalPanel \/>/)
  assert.equal(existsSync(new URL('../src/components/CodeTerminal.jsx', import.meta.url)), false)
})

test('UX-003: semáforos nativos en macOS con la isla como respaldo; sin retardo al cerrar y sin errores tragados', () => {
  const tb = src('components/TitleBar.jsx')
  assert.match(tb, /native_controls/)
  assert.match(tb, /<Show when=\{isMac && !nativeCtl\(\)\}>/)
  assert.doesNotMatch(tb, /setTimeout\(\(\) => callNow/)
  assert.doesNotMatch(tb, /\.catch\(\(\) => \{\}\)/)
  const d = readFileSync(new URL('../../desktop.py', import.meta.url), 'utf8')
  assert.match(d, /setTitlebarAppearsTransparent_\(True\)/)
  assert.match(d, /NSWindowStyleMaskFullSizeContentView/)
  assert.match(d, /ANDROMEDA_NATIVE_TRAFFIC/)
})
