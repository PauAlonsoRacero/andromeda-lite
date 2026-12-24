// ACC-03 (D5): aviso «carpeta en uso» — lógica pura (parseo del 409, texto, esperar, worktree) y paridad de claves en 6 idiomas.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { parseBusy, busyText, waitFree, openWorktree, worktreeName } from '../src/services/folderBusy.js'
import { validWorktreeName } from '../src/widgets/codeMode.js'

const R409 = { error: true, error_key: 'err.folder_busy', folder: 'abc123', options: ['wait', 'worktree'],
  holder: { job_id: 'j1', title: 'Arreglar login', mode: 'ask', origin: 'job', started: 1, same_app: true } }
const tp = (k) => ({ 'pmn.fb_in_use_by': 'En uso por «{task}»', 'pmn.fb_in_use': 'En uso', 'pmn.fb_in_use_thread': 'Hilo',
  'pmn.fb_in_use_schedule': 'Programada', 'pmn.fb_other_window': 'Otra ventana' })[k] || k

test('solo un 409 err.folder_busy es «carpeta ocupada»', () => {
  assert.equal(parseBusy(400, R409), null)
  assert.equal(parseBusy(409, { error_key: 'otra' }), null)
  const b = parseBusy(409, R409)
  assert.deepEqual(b, { folder: 'abc123', holder: { jobId: 'j1', title: 'Arreglar login', origin: 'job', sameApp: true }, canWorktree: true })
  assert.equal(parseBusy(409, { ...R409, folder: '' }).canWorktree, false)          // workspace global: no hay worktree que crear
})

test('texto: título si se sabe; si no, origen; otra ventana nunca muestra título', () => {
  assert.equal(busyText(parseBusy(409, R409), tp), 'En uso por «Arreglar login»')
  assert.equal(busyText(parseBusy(409, { ...R409, holder: { ...R409.holder, title: '', origin: 'thread' } }), tp), 'Hilo')
  assert.equal(busyText(parseBusy(409, { ...R409, holder: { ...R409.holder, title: '', origin: 'schedule' } }), tp), 'Programada')
  assert.equal(busyText(parseBusy(409, { ...R409, holder: { ...R409.holder, same_app: false } }), tp), 'Otra ventana')
})

test('esperar: sondea hasta que la carpeta queda libre y se puede cancelar', async () => {
  const urls = []
  let n = 0
  const ok = await waitFree('abc123', { get: async (u) => { urls.push(u); n++; if (n === 2) throw new Error('red'); return { busy: n < 4 } },
    sleep: async () => {}, stepMs: 1, maxMs: 100 })
  assert.equal(ok, true)
  assert.equal(urls[0], '/api/code/folders/abc123/lease')
  assert.equal(await waitFree('x', { get: async () => ({ busy: true }), sleep: async () => {}, stepMs: 1, maxMs: 5 }), false)
  assert.equal(await waitFree('x', { get: async () => ({ busy: false }), sleep: async () => {}, cancelled: () => true }), false)
})

test('worktree nuevo: nombre válido y reutiliza la ruta de worktrees existente', async () => {
  assert.ok(validWorktreeName(worktreeName(1797358282272)))
  const llamadas = []
  const id = await openWorktree('abc123', async (u, b) => { llamadas.push([u, b]); return { id: 'wt9' } }, 1797358282272)
  assert.equal(id, 'wt9')
  assert.equal(llamadas[0][0], '/api/code/folders/abc123/worktrees')
  await assert.rejects(openWorktree('abc123', async () => ({})))
})

test('claves del aviso en los 6 idiomas', async () => {
  const claves = ['pmn.fb_in_use_by', 'pmn.fb_in_use', 'pmn.fb_in_use_thread', 'pmn.fb_in_use_schedule', 'pmn.fb_other_window',
    'pmn.fb_one_writer', 'pmn.fb_wait', 'pmn.fb_waiting', 'pmn.fb_worktree', 'pmn.fb_dismiss', 'pmn.fb_error']
  for (const l of ['es', 'en', 'de', 'zh', 'fr', 'ca']) {
    const d = (await import(`../src/i18n/pmn/${l}.js`)).default
    for (const k of claves) assert.ok(typeof d[k] === 'string' && d[k].length > 0, `${l} ${k}`)
    assert.ok(d['pmn.fb_in_use_by'].includes('{task}'), l)
    const m = (await import(`../src/i18n/${l}.js`)).default
    assert.ok(m['err.folder_busy'], l)
  }
})
