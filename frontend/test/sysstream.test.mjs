import test from 'node:test'
import assert from 'node:assert/strict'
import { pushRing, series, parseEvents, fmtBytes, fmtRate, statusOf, niceMax, openStream } from '../src/services/sysstream.js'

test('el anillo no pasa de 300 y conserva lo último', () => {
  let r = []
  for (let i = 0; i < 305; i++) r = pushRing(r, i)
  assert.equal(r.length, 300); assert.equal(r[0], 5); assert.equal(r.at(-1), 304)
})
test('series deja null donde falta el dato', () => {
  assert.deepEqual(series([{ a: 1 }, {}, { a: NaN }, { a: 3 }], (s) => s.a), [1, null, null, 3])
})
test('parseEvents guarda el trozo incompleto y descarta JSON roto', () => {
  const { events, rest } = parseEvents('retry: 3000\n\ndata: {"a":1}\n\ndata: {x\n\ndata: {"b"')
  assert.deepEqual(events, [{ a: 1 }]); assert.equal(rest, 'data: {"b"')
})
test('formatos', () => {
  assert.equal(fmtBytes(0), '0 B'); assert.equal(fmtBytes(1536), '1.5 KB'); assert.equal(fmtBytes(null), '—'); assert.equal(fmtRate(2048), '2.0 KB/s')
})
test('estado del punto: rojo / ámbar / verde', () => {
  assert.equal(statusOf({ reachable: false, models: [] }), 'red')
  assert.equal(statusOf(null), 'red')
  assert.equal(statusOf({ reachable: true, models: [] }), 'amber')
  assert.equal(statusOf({ reachable: true, models: [{}] }), 'green')
  assert.equal(statusOf({ reachable: true, models: [{}] }, [{ severity: 'warn' }]), 'amber')
  assert.equal(statusOf({ reachable: true, models: [{}] }, [{ severity: 'info' }]), 'green')
})
test('niceMax es potencia de 2 con suelo 1 KB', () => {
  assert.equal(niceMax([null, 0]), 1024); assert.equal(niceMax([3000, null]), 4096)
})
test('openStream recibe muestras y stop() aborta', async () => {
  let aborted = false, got = []
  const enc = new TextEncoder()
  const fetchImpl = async (_u, { signal }) => {
    signal.addEventListener('abort', () => { aborted = true })
    let n = 0
    return { ok: true, body: { getReader: () => ({ read: async () => {
      if (n++ === 0) return { value: enc.encode('data: {"sample":{"x":1}}\n\n'), done: false }
      await new Promise((r) => setTimeout(r, 30)); return { done: true }
    } }) } }
  }
  const stop = openStream({ fetchImpl, onSample: (e) => got.push(e) })
  await new Promise((r) => setTimeout(r, 15))
  stop()
  assert.deepEqual(got[0], { sample: { x: 1 } }); assert.ok(aborted)
})
