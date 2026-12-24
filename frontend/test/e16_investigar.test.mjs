/** E16: el panel «Investigar». */
import test from 'node:test'
import assert from 'node:assert/strict'
import { asText, chips, follow, numbering, parseHosts, steer, stepLine } from '../src/services/research.js'

const tr = (k, v) => k + (v ? JSON.stringify(v) : '')
const sse = (vs) => new Response(vs.map((v) => `data: ${JSON.stringify(v)}\n\n: sigue\n\n`).join(''))
const V = {
  status: 'done', phase: 'done', steers: [], tasks: [], sources: [{ id: 1, title: 'A', url: 'https://a.es', used: true }, { id: 4, title: 'mi.pdf', url: '', used: true }],
  cites: { '4 §2': { source: 4 }, '1 §1': { source: 1 }, '1 §3': { source: 1 } },
  report: { title: 'T', sections: [{ title: 'S', paragraphs: [[{ text: 'Uno.', cites: ['4 §2'] }, { text: 'Dos.', cites: ['1 §1', '1 §3', '4 §2'] }]] }] },
}
test('los números siguen el orden de lectura y cada fuente tiene uno solo', () => {
  assert.deepEqual(numbering(V), { 4: 1, 1: 2 })
  assert.deepEqual(chips(['1 §1', '1 §3', '4 §2'], V, numbering(V)), [{ n: 2, refs: ['1 §1', '1 §3'] }, { n: 1, refs: ['4 §2'] }])
  assert.equal(asText(V), '# T\n\n## S\n\nUno [1]. Dos [2][1].\n\n[1] mi.pdf\n[2] A — https://a.es')
})
test('los sitios se escriben de cualquier forma', () => {
  assert.deepEqual(parseHosts('ine.es, https://www.BOE.es/x?y  *.gob.es;ine.es'), { ok: ['ine.es', 'boe.es', 'gob.es'], bad: [] })
  assert.deepEqual(parseHosts('hola 127.0.0.1 yo@a.es'), { ok: [], bad: ['hola', '127.0.0.1', 'yo@a.es'] })
})
test('un corte de la conexión se reintenta hasta el final', async () => {
  const vistos = []
  let n = 0
  const fin = await follow('a', (v) => vistos.push(v.k), { wait: async () => {}, fetchFn: async (u) => { assert.equal(u, '/api/research/a/events'); n++; if (n === 2) throw new TypeError('red'); return n === 1 ? sse([{ k: 1, status: 'running' }]) : sse([{ k: 2, status: 'running' }, { k: 3, status: 'done' }]) } })
  assert.deepEqual([vistos, fin.k, n], [[1, 2, 3], 3, 3])
})
test('si no existe o el servidor no vuelve, se deja', async () => {
  assert.equal(await follow('a', () => {}, { fetchFn: async () => new Response('{}', { status: 404 }) }), null)
  let n = 0
  assert.equal(await follow('a', () => {}, { wait: async () => {}, fetchFn: async () => { n++; throw new TypeError('red') } }), null)
  assert.equal(n, 6)
})
test('se dice lo que está pasando', () => {
  const r = { ...V, status: 'running', phase: 'search', tasks: [{ q: 'placas', status: 'running' }] }
  assert.equal(stepLine(r, tr), 'placas')
  assert.equal(stepLine({ ...r, steers: [{ status: 'queued' }] }, tr), 'rs.st_steering')
  assert.equal(stepLine({ ...r, phase: 'write' }, tr), 'rs.ph_write')
  assert.equal(stepLine(V, tr), 'rs.st_done{"n":2}')
})
test('el rechazo del servidor llega con su motivo', async () => {
  await assert.rejects(steer('a', {}, { fetchFn: async () => new Response('{"detail":"no hay nada que cambiar"}', { status: 400 }) }), /nada que cambiar/)
})
test('un enlace del documento se ve como enlace y vuelve igual al guardar', async () => {
  const { inlineToHtml, inlineOf } = await import('../src/artifacts/docs/docmodel.js')
  const url = 'https://a.es/x*y*?a=1&b=2#:~:text=uno%20dos'
  assert.equal(inlineToHtml(`**Sí** [1](${url}).`), `<b>Sí</b> <a href="${url.replace('&', '&amp;')}" title="${url.replace('&', '&amp;')}">1</a>.`)
  assert.equal(inlineToHtml('[x](javascript:alert(1)) <b>'), '[x](javascript:alert(1)) &lt;b&gt;')
  const text = (textContent) => ({ nodeType: 3, textContent })
  const a = (href, t) => ({ nodeType: 1, nodeName: 'A', childNodes: [text(t)], getAttribute: (k) => (k === 'href' ? href : null) })
  assert.equal(inlineOf(a(url, '1')), `[1](${url})`)
  assert.equal(inlineOf(a('javascript:x', '1')), '1')
})
