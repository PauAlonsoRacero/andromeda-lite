// 22-dic: Andromeda Code de principio a fin — memoria entre turnos, comandos «/», aviso de carpeta ocupada, tareas huérfanas y pasos.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { codeHistory, sessionWork, toCompact, compactOf, saveCompact, HIST_MAX } from '../src/services/codeSession.js'
import { CODE_COMMANDS, codeCatalog, codeSlashOf, projectDraft, contextUse, runCodeCommand } from '../src/services/codeCommands.js'
import { stopHolder } from '../src/services/folderBusy.js'
import { chatStat, chatInput, chatLabel } from '../src/services/stepgroups.js'

const src = (p) => readFileSync(new URL('../src/' + p, import.meta.url), 'utf8')
const msg = (i, role = i % 2 ? 'assistant' : 'user', extra = {}) => ({ id: 'm' + i, role, content: 'texto ' + i, ...extra })
const tp = (k) => k

test('el historial de Code lleva más turnos y respuestas largas, con tope', () => {
  const h = codeHistory([...Array.from({ length: 30 }, (_, i) => msg(i)), msg(30, 'user')], 'texto 30')
  assert.equal(h.length, HIST_MAX)
  assert.equal(h.at(-1).content, 'texto 29')                       // el mensaje que se envía no se repite
  assert.equal(codeHistory([msg(0, 'assistant', { content: 'x'.repeat(5000) })])[0].content.length, 5000)
  assert.ok(codeHistory(Array.from({ length: 20 }, (_, i) => msg(i, 'user', { content: 'x'.repeat(9000) }))).reduce((n, m) => n + m.content.length, 0) <= 40000)
})

test('las acciones anteriores viajan sin contenido ni salida', () => {
  const w = sessionWork([msg(1, 'assistant', { metadata: { agent_steps: [{ name: 'edit_file', args: { path: 'a.py', find: 'SECRETO' }, ok: true, result: 'SALIDA' }, { name: 'run_command', args: { command: 'pytest' }, ok: false }] } })])
  assert.deepEqual(w.map(x => [x.tool, x.ok]), [['edit_file', true], ['run_command', false]])
  assert.doesNotMatch(JSON.stringify(w), /SECRETO|SALIDA/)
})

test('/compact: el resumen sustituye a lo anterior y se puede volver a resumir', () => {
  const mem = new Map(), st = { getItem: k => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v) }
  const msgs = Array.from({ length: 6 }, (_, i) => msg(i))
  const c = toCompact(msgs)
  assert.equal(c.lastId, 'm5'); assert.equal(c.messages.length, 6)
  saveCompact('c1', { lastId: c.lastId, messages: [{ role: 'system', content: 'RESUMEN' }] }, st)
  const h = codeHistory([...msgs, msg(6), msg(7)], '', compactOf('c1', st))
  assert.deepEqual(h.map(m => m.content), ['RESUMEN', 'texto 6', 'texto 7'])
  assert.deepEqual(toCompact([...msgs, msg(6)], compactOf('c1', st)).messages.map(m => m.content), ['RESUMEN', 'texto 6'])
  assert.equal(compactOf('otra', st), null)
  assert.equal(codeHistory([msg(8)], '', compactOf('c1', st)).length, 1)      // si se borró el mensaje cubierto, vuelve el historial normal
})

test('comandos: los de Code ganan, los de la carpeta no pisan a ninguno', () => {
  const cat = codeCatalog([{ name: 'plan', source: 'builtin' }, { name: 'review', source: 'builtin' }], [{ name: 'plan', text: 'x' }, { name: 'review', text: 'x' }, { name: 'mio', text: 'x' }], tp)
  assert.equal(cat.filter(c => c.name === 'plan').length, 1)
  assert.equal(cat.find(c => c.name === 'plan').source, 'code')
  assert.equal(cat.find(c => c.name === 'review').source, 'builtin')
  assert.equal(cat.find(c => c.name === 'mio').kind, 'project')
  assert.deepEqual(codeSlashOf('/btw ¿qué haces?'), { name: 'btw', args: '¿qué haces?' })
  assert.equal(codeSlashOf('/diff de ayer'), null)                          // no admite argumentos: es texto normal
  assert.equal(codeSlashOf('explica /plan'), null)
})

test('un comando de la carpeta queda como borrador: nunca se envía solo', async () => {
  const own = { name: 'mio', text: 'Revisa $ARGUMENTS ya' }, log = []
  await runCodeCommand({ name: 'mio', args: 'api $& x', own }, { tp, draft: (x) => log.push(['draft', x]), send: () => log.push(['send']) })
  assert.deepEqual(log, [['draft', 'Revisa api $& x ya']])
  assert.equal(projectDraft({ text: 'Hola' }, 'x'), 'Hola\n\nx')
})

test('/plan, /diff, /btw y /compact usan lo que ya existe', async () => {
  let perm = 'ask'; const panes = [], posts = [], saved = []
  const d = { tp, note() {}, openPane: (k) => panes.push(k), permission: () => perm, setPermission: (m) => { perm = m }, jobId: () => null, model: () => 'm', conv: () => 'c', incognito: () => false,
    history: () => Array.from({ length: 6 }, (_, i) => msg(i)), saveCompact: (m) => saved.push(m),
    post: async (u, b) => { posts.push([u, b]); return u.endsWith('compact') ? { messages: [{ role: 'system', content: 'R' }], info: {} } : { answer: 'Sí' } } }
  assert.equal(await runCodeCommand({ name: 'plan', args: '' }, d), 'pmn.cs_plan_on'); assert.equal(perm, 'plan')
  await runCodeCommand({ name: 'plan', args: '' }, d); assert.equal(perm, 'ask')
  await runCodeCommand({ name: 'diff', args: '' }, d); assert.deepEqual(panes, ['changes'])
  assert.equal(await runCodeCommand({ name: 'btw', args: 'hola' }, d), 'pmn.cs_btw_idle'); assert.equal(posts.length, 0)
  assert.match(await runCodeCommand({ name: 'btw', args: 'hola' }, { ...d, jobId: () => 'j1' }), /Sí$/)
  assert.equal(await runCodeCommand({ name: 'compact', args: 'api' }, d), 'pmn.cs_compact_done')
  assert.equal(posts.at(-1)[1].instructions, 'api'); assert.equal(saved.length, 1)
  assert.equal(await runCodeCommand({ name: 'compact', args: '' }, { ...d, history: () => [msg(1)] }), 'pmn.cs_compact_short')
})

test('/doctor enseña lo que falla y no se rompe si algo no responde', async () => {
  const txt = await runCodeCommand({ name: 'doctor', args: '' }, { tp, model: () => '', folderId: () => 'f', folderName: () => 'app',
    get: async (u) => { if (u.endsWith('/git')) throw new Error('no'); return u.endsWith('/lease') ? { busy: true, holder: { title: 'Otra' } } : {} } })
  for (const l of ['✗ pmn.cs_doc_model', '✓ pmn.cs_doc_folder: app', '✗ pmn.cs_doc_git', '✗ pmn.cs_doc_free: Otra']) assert.ok(txt.includes(l), l)
})

test('/context: uso medido o nada, nunca una cifra inventada', () => {
  assert.deepEqual(contextUse({ recent: [{ num_ctx: 1000, prompt_eval_count: 200, eval_count: 50 }] }), { used: 250, total: 1000, pct: 25 })
  assert.equal(contextUse({ recent: [] }), null)
})

test('los textos de los comandos están en los 6 idiomas', async () => {
  for (const l of ['es', 'en', 'de', 'zh', 'fr', 'ca']) {
    const s = src(`i18n/pmn/${l}.js`)
    for (const k of [...Object.keys(CODE_COMMANDS), 'plan_on', 'btw_idle', 'compact_done', 'init_prompt', 'doc_free']) assert.ok(s.includes(`'pmn.cs_${k}'`), `${l} ${k}`)
  }
})

test('carpeta ocupada: detener la otra tarea y esperar a que la suelte', async () => {
  const log = []; let n = 0
  const ok = await stopHolder({ folder: 'f', holder: { jobId: 'j 1' } }, { post: async (u) => log.push(u), get: async () => ({ busy: ++n < 3 }), sleep: async () => {} })
  assert.equal(ok, true); assert.deepEqual(log, ['/api/agent/jobs/j%201/cancel'])
})

test('carpeta ocupada: el mensaje se reenvía (cerrar antes el aviso lo perdía)', () => {
  assert.doesNotMatch(src('components/CodeBusyNotice.jsx'), /onClose\?\.\(\);\s*props\.onRetry/)
})

test('pasos: el cambio de edit_file se ve y uno denegado no dice «Editó»', () => {
  const s = { name: 'edit_file', args: { path: 'a.py', find: 'a - b', replace: 'a + b\nc' }, ok: true }
  assert.match(chatInput(s).diff, /\+ a \+ b/)
  assert.deepEqual(chatStat(s), { add: 2, del: 1 })
  assert.equal(chatStat({ ...s, ok: false }), null)
  assert.equal(chatLabel({ ...s, ok: false }, k => k + ' {x}'), 'ag.did_not a.py')
})

test('en Code no salen los chips de siguiente paso', () => {
  assert.match(src('components/Chat.jsx'), /<Show when=\{!props\.codeView\}><NextStepChips/)
})
