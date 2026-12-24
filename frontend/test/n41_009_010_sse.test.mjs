import test from 'node:test'
import assert from 'node:assert/strict'
import { createSseParser, consumeSse, createSmoother } from '../src/services/sse.js'

const enc = new TextEncoder()
function readerOf(chunks, { throwAt = null } = {}) {
  let i = 0, cancelled = false
  return {
    cancelled: () => cancelled,
    async read() {
      if (throwAt === i) throw Object.assign(new Error('boom'), { name: 'TypeError' })
      if (i >= chunks.length) return { done: true, value: undefined }
      const c = chunks[i++]
      return { done: false, value: typeof c === 'string' ? enc.encode(c) : c }
    },
    async cancel() { cancelled = true },
  }
}
function run(chunks, extra = {}) {
  const ev = { tokens: [], complete: [], errors: [] }
  const r = readerOf(chunks, extra.reader)
  const p = consumeSse(r, {
    onToken: (c, s) => { ev.tokens.push([c, s]); extra.onToken?.(c) },
    onComplete: (m) => { ev.complete.push(m); extra.onComplete?.(m) },
    onError: (e) => ev.errors.push(e),
  })
  return p.then(() => ({ ev, r }))
}
const tok = (c) => `data: ${JSON.stringify({ content: c, specialist_id: 'a', is_final: false })}\n\n`
const fin = `data: ${JSON.stringify({ content: '', is_final: true, metadata: { ok: 1 } })}\n\n`

test('N41-009: EOF sin final ni DONE = incompleto, nunca complete', async () => {
  const { ev } = await run([tok('hola')])
  assert.equal(ev.complete.length, 0)
  assert.equal(ev.errors.length, 1)
  assert.equal(ev.errors[0].incomplete, true)
  assert.deepEqual(ev.tokens.map(x => x[0]), ['hola'])
})
test('N41-009: DONE sin final = incompleto', async () => {
  const { ev } = await run([tok('x'), 'data: [DONE]\n\n'])
  assert.equal(ev.complete.length, 0); assert.equal(ev.errors[0].incomplete, true)
})
test('N41-009: final válido completa una vez y cierra el reader', async () => {
  const { ev, r } = await run([tok('a'), fin, fin, 'data: [DONE]\n\n'])
  assert.equal(ev.complete.length, 1); assert.equal(ev.errors.length, 0); assert.equal(r.cancelled(), true)
})
test('N41-009: último evento sin salto final se vacía en EOF (decoder + buffer)', async () => {
  const { ev } = await run([tok('a'), fin.trimEnd()])
  assert.equal(ev.complete.length, 1); assert.equal(ev.errors.length, 0)
})
test('N41-009: un callback que lanza es visible (onError), no se silencia', async () => {
  const { ev } = await run([tok('a'), tok('b'), fin], { onToken: () => { throw new Error('ui roto') } })
  assert.equal(ev.errors.length, 1); assert.match(ev.errors[0].message, /ui roto/)
  assert.equal(ev.complete.length, 0)
})
test('N41-009: JSON malformado se ignora; error de lectura = un solo error', async () => {
  const a = await run(['data: {mal\n\n', tok('ok'), fin])
  assert.equal(a.ev.complete.length, 1); assert.equal(a.ev.tokens.length, 1)
  const b = await run([tok('p')], { reader: { throwAt: 1 } })
  assert.equal(b.ev.errors.length, 1); assert.equal(b.ev.complete.length, 0)
})
test('N41-009: UTF-8 partido entre trozos', async () => {
  const bytes = enc.encode(tok('añ😀'))
  const cut = bytes.indexOf(0xF0) + 2
  const { ev } = await run([bytes.slice(0, cut), bytes.slice(cut), enc.encode(fin)])
  assert.equal(ev.tokens[0][0], 'añ😀'); assert.equal(ev.complete.length, 1)
})

function parseAll(text, cuts) {
  const out = []; const p = createSseParser(d => out.push(d))
  let prev = 0
  for (const c of [...cuts, text.length]) { p.push(text.slice(prev, c)); prev = c }
  p.end(); return out
}
test('N41-012: parser invariante a TODAS las particiones (CRLF, CR, comentarios, multi-data)', () => {
  const text = ': hola\r\ndata: a\r\ndata: b\r\n\r\ndata: c\r\rdata:d\n\ndata: último\r\n'
  const ref = parseAll(text, [])
  assert.deepEqual(ref, ['a\nb', 'c', 'd', 'último'])
  for (let i = 0; i <= text.length; i++) assert.deepEqual(parseAll(text, [i]), ref, `corte ${i}`)
  for (let i = 0; i < text.length; i++) for (let j = i; j <= text.length; j++) assert.deepEqual(parseAll(text, [i, j]), ref, `cortes ${i},${j}`)
})
test('N41-012: límite de evento acotado', () => {
  const p = createSseParser(() => {}, { maxEventChars: 50 })
  assert.throws(() => { p.push('data: ' + 'x'.repeat(100) + '\n') }, /too large/)
  const q = createSseParser(() => {}, { maxEventChars: 50 })
  assert.throws(() => { for (let i = 0; i < 20; i++) q.push('data: xxxx\n') }, /too large/)
})

// ── smoother (N41-010) ──
function fakeRaf() {
  let cbs = [], id = 0, now = 0
  return {
    raf: (cb) => { cbs.push([++id, cb]); return id },
    caf: (h) => { cbs = cbs.filter(([i]) => i !== h) },
    step() { const c = cbs; cbs = []; now += 16.7; c.forEach(([, cb]) => cb(now)) },
    count: () => cbs.length,
  }
}
test('N41-010: dos flush no inmediatos terminan ambos; cancel resuelve a los que esperan', async () => {
  const f = fakeRaf(); const out = []
  const s = createSmoother((t, sp) => out.push([t, sp]), { raf: f.raf, caf: f.caf, reducedMotion: () => false, hidden: () => false })
  s.push('hola mundo', 'A')
  let d1 = false, d2 = false
  const p1 = s.flush({ immediate: false }).then(() => { d1 = true })
  const p2 = s.flush({ immediate: false }).then(() => { d2 = true })
  for (let i = 0; i < 50 && f.count(); i++) f.step()
  f.step()
  await Promise.all([p1, p2])
  assert.ok(d1 && d2); assert.equal(out.map(o => o[0]).join(''), 'hola mundo')
  s.push('zzz', 'A')
  const p3 = s.flush({ immediate: false }); s.cancel()
  await p3
  assert.equal(s.pending(), 0)
})
test('N41-010: autoría A/B conservada en cola; cancel reinicia autor', () => {
  const f = fakeRaf(); const out = []
  const s = createSmoother((t, sp) => out.push([t, sp]), { raf: f.raf, caf: f.caf, reducedMotion: () => false, hidden: () => false, maxPerFrame: 3 })
  s.push('aaaaaa', 'A'); s.push('bbbbbb', 'B')
  for (let i = 0; i < 20 && f.count(); i++) f.step()
  const by = (k) => out.filter(o => o[1] === k).map(o => o[0]).join('')
  assert.equal(by('A'), 'aaaaaa'); assert.equal(by('B'), 'bbbbbb')
  s.cancel(); out.length = 0
  s.push('c', null); s.flush()
  assert.deepEqual(out, [['c', null]])
})
test('N41-010: Unicode no se parte, hidden y movimiento reducido emiten directo', () => {
  const f = fakeRaf(); const out = []
  const s = createSmoother((t) => out.push(t), { raf: f.raf, caf: f.caf, reducedMotion: () => false, hidden: () => false, maxPerFrame: 1 })
  s.push('😀😀', 'A')
  for (let i = 0; i < 10 && f.count(); i++) f.step()
  assert.equal(out.join(''), '😀😀'); assert.ok(out.every(x => x.length % 2 === 0))
  const o2 = []; const h = createSmoother(t => o2.push(t), { raf: f.raf, caf: f.caf, hidden: () => true })
  h.push('x'); assert.deepEqual(o2, ['x'])
  const o3 = []; const r = createSmoother(t => o3.push(t), { raf: f.raf, caf: f.caf, reducedMotion: () => true, hidden: () => false })
  r.push('y'); assert.deepEqual(o3, ['y'])
})
