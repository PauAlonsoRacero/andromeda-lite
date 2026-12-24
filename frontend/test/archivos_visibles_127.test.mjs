// ARCHIVOS (23-dic): la tarjeta de lo creado sale en el chat, en Code y en el hilo, y abre el archivo de SU carpeta.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { emptyRun, applyEvents } from '../src/services/agentRun.js'
import { coverPlan, viewUrl, headCards } from '../src/services/fileCard.js'
import { rawUrl, openPlan, openOutput, downloadOutput } from '../src/services/outputActions.js'
import { outputCards } from '../src/services/reveal.js'
import { stableMessages } from '../src/services/threads.js'

const src = (p) => readFileSync(new URL('../src/' + p, import.meta.url), 'utf8')
const run = (...ev) => applyEvents(emptyRun(), ev, ev.length).outputs

test('el archivo recuerda la carpeta de Code y no se duplica al retocarlo', () => {
  const o = run({ type: 'output_created', path: 'a.html', size: 1, folder: 'f1' }, { type: 'output_created', path: 'a.html', size: 5, folder: 'f1', op: 'edited' })
  assert.equal(o.length, 1)
  assert.deepEqual([o[0].folder, o[0].size, o[0].op], ['f1', 5, undefined])
  assert.equal(run({ type: 'output_created', path: 'b.md', op: 'edited' })[0].op, 'edited')
})

test('lo movido o borrado pierde su tarjeta; el artefacto se conserva', () => {
  const o = run({ type: 'output_created', path: 'a.md' }, { type: 'output_created', path: 'b.md' }, { type: 'tool', name: 'move', ok: true, args: { src: 'a.md', dst: 'b.md' } },
    { type: 'output_created', path: 'd/x.md' }, { type: 'tool', name: 'delete', ok: true, args: { path: 'd' } },
    { type: 'output_created', artifact: 'art1', title: 'Informe', format: 'docs' })
  assert.deepEqual(o.map(x => x.artifact || x.path), ['b.md', 'art1'])
  assert.equal(outputCards(o).length, 2)
})

test('todas las direcciones llevan la carpeta', () => {
  const o = { path: 'web/mi página.html', folder: 'f 1' }
  assert.equal(viewUrl(o), '/api/code/folders/f%201/fs/view/web/mi%20p%C3%A1gina.html')
  assert.equal(coverPlan(o).src, viewUrl(o))
  assert.match(coverPlan({ path: 'a.docx', folder: 'f1' }).src, /preview\?path=a\.docx&folder=f1$/)
  assert.match(rawUrl({ path: 'a.md', folder: 'f1' }), /&folder=f1$/)
  assert.equal(viewUrl({ path: 'a.html', project: 'p1' }), '/api/projects/p1/view/a.html')
  assert.equal(viewUrl({ path: 'a.html' }, { scripts: true, v: 3 }), '/api/files/view/a.html?v=3&scripts=1')
  assert.deepEqual(outputCards([], [{ ok: true, action: 'write', path: 'n.md' }], { project: 'p1' }), [{ path: 'n.md', size: undefined, project: 'p1' }])
})

test('abrir y descargar en escritorio usan esa carpeta', async () => {
  const calls = []
  const o = { path: 'a.docx', folder: 'f1' }
  assert.equal(openPlan(o, true).how, 'system')
  await openOutput(o, { desktop: true, post: async (u, b) => { calls.push(b); return { opened: true } } })
  await downloadOutput(o, { desktop: true, download: async (...a) => { calls.push(a); return { ok: true } } })
  assert.deepEqual(calls, [{ path: 'a.docx', folder: 'f1', app: 'default' }, ['a.docx', null, 'f1']])
})

test('con muchos archivos se enseñan primero los que se abren tal cual', () => {
  const files = ['a.py', 'b.py', 'c.py', 'd.py', 'index.html', 'g.md'].map(path => ({ path }))
  const { head, rest } = headCards(files)
  assert.deepEqual(head.map(f => f.path), ['index.html', 'g.md', 'a.py', 'b.py'])
  assert.equal(rest.length, 2)
  assert.equal(headCards(files.slice(0, 3)).rest.length, 0)
})

test('el sondeo del hilo no recrea los mensajes que no cambian', () => {
  const a = [{ id: '1', data: { files: [{ path: 'a' }] } }]
  const b = stableMessages(a, [{ id: '1', data: { files: [{ path: 'a' }] } }, { id: '2', data: {} }])
  assert.equal(b[0], a[0])
  assert.equal(b.length, 2)
})

test('Code ya no quita las tarjetas, el fallo las conserva y el hilo las pinta', () => {
  assert.doesNotMatch(src('components/MessageBubble.jsx'), /folderId \? \[\]/)
  assert.doesNotMatch(src('components/Chat.jsx'), /outputs\?\.length && !inCode/)
  assert.match(src('components/Chat.jsx'), /failMessage\(reqId, [^\n]+outputsMeta\(res\)\)/)
  assert.match(src('components/ThreadView.jsx'), /<FileCards files=\{m\.data\.files\}/)
  assert.match(src('components/ThreadView.jsx'), /<FileCards files=\{liveFiles\(\)\}/)
  for (const l of ['es', 'en', 'ca', 'de', 'fr', 'zh']) assert.match(src(`i18n/pmn/${l}.js`), /'pmn\.out\.more': ".*\{n\}/)
})
