// UX-007 (agrupación del panel de Progreso), UX-008 (pasos del chat: etiquetas, entrada real, rutas, modos de vista),
// UX-014 (iconos SVG en vez de emojis). Lógica pura de services/stepgroups.js + comprobaciones del fuente.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { groupSteps, groupLabel, stepKey, aggregate, loadOpenGroups, toggleOpenGroup, displayPath,
         groupChatSteps, chatLabel, chatGroupLabel, chatInput, clip, isMarker, VIEW_MODES, nextViewMode } from '../src/services/stepgroups.js'

const src = (p) => readFileSync(new URL(`../src/${p}`, import.meta.url), 'utf8')
const T = { 'ag.did_write': 'Creó {x}', 'ag.did_edit': 'Editó {x}', 'ag.did_read_n': 'Leyó {n} archivos', 'ag.did_run': 'Ejecutó {x}',
            'ag.did_tool': 'Usó {x}', 'mk.build': 'Creando la página' }
const t = (k) => T[k] ?? k

test('UX-007: la secuencia de la captura (2 edit_file fallidos + 3 write_file) cabe en ≤ 5 filas', () => {
  const pasos = [
    { id: 'a1', text: 'Usar skill crear-pagina-web', status: 'hecho' },
    { id: 'a2', text: 'Editar index.html (2)', status: 'fallido' },
    { id: 'a3', text: 'Escribir index.html', status: 'fallido' },
    { id: 'a4', text: 'Escribir index.html (2)', status: 'hecho' },
    { id: 'a5', text: 'Leer index.html', status: 'hecho' },
  ]
  const g = groupSteps(pasos)
  assert.ok(g.length <= 5)
  const esc = g.find(x => x.key.endsWith('Escribir index.html'))
  assert.equal(esc.items.length, 2)
  assert.equal(esc.count, 3)
  assert.equal(groupLabel(esc), 'Escribir index.html ×3')
  assert.equal(esc.incident, true, 'un éxito tras un fallo conserva el aviso')
  assert.equal(esc.failed, false)
  const ed = g.find(x => x.key.endsWith('Editar index.html'))
  assert.equal(ed.failed, true, 'un error no resuelto sigue visible')
  assert.equal(groupLabel(ed), 'Editar index.html ×2')
})

test('UX-007: un paso sin texto ni objetivo se funde con el siguiente; los distintos no se agrupan', () => {
  const g = groupSteps([{ id: 'x', text: '', status: 'hecho' }, { id: 'y', text: 'Leer a.md', status: 'hecho' }, { id: 'z', text: 'Leer b.md', status: 'hecho' }])
  assert.equal(g.length, 2)
  assert.deepEqual(g[0].items.map(i => i.id), ['x', 'y'])
  assert.equal(stepKey({ kind: 'marker', text: 'Verificando' }), '')
  assert.equal(stepKey({ group_key: 'k1', text: 'a' }), 'k1')
  assert.deepEqual(aggregate([{ status: 'fallido' }, { status: 'hecho' }]), { status: 'hecho', incident: true, failed: false, failures: 1 })
})

test('UX-007: el estado desplegado de cada grupo se guarda por sesión', () => {
  const m = new Map(); const store = { getItem: (k) => m.get(k) ?? null, setItem: (k, v) => m.set(k, v) }
  let open = loadOpenGroups(store)
  open = toggleOpenGroup(open, 'g-a2', store)
  assert.ok(loadOpenGroups(store).has('g-a2'))
  open = toggleOpenGroup(open, 'g-a2', store)
  assert.ok(!loadOpenGroups(store).has('g-a2'))
})

test('UX-008: marcadores sin agrupar, destinos distintos separados, etiquetas humanas y sin rutas del HOME', () => {
  const pasos = [
    { n: 1, kind: 'marker', label_key: 'mk.build' },
    { n: 2, name: 'read_file', args: { path: '/Users/pau/p/a.md' }, ok: true },
    { n: 3, name: 'read_file', args: { path: '/Users/pau/p/b.md' }, ok: true },
    { n: 4, name: 'write_file', args: { path: '/Users/pau/p/index.html', content: '<h1>hola</h1>' }, ok: true },
    { n: 5, name: 'edit_file', args: { path: 'index.html', old_string: 'a', new_string: 'b' }, ok: false, result: 'no encontrado' },
    { n: 6, name: 'edit_file', args: {}, ok: false },
  ]
  const g = groupChatSteps(pasos)
  assert.equal(g.length, 6)
  assert.ok(g[0].marker && isMarker(g[0].items[0]))
  assert.equal(chatLabel(g[0].items[0], t), 'Creando la página')
  const repeats = groupChatSteps([pasos[1], { ...pasos[1], n: 7 }])
  assert.equal(chatGroupLabel(repeats[0], t), 'Leyó 3 archivos'.replace('3', '2'))
  assert.equal(chatLabel(pasos[3], t), 'Creó index.html')
  assert.equal(g[4].failures + g[5].failures, 2)
  for (const x of g.flatMap(x => x.items)) assert.doesNotMatch(chatLabel(x, t), /\/Users\//)
  assert.equal(displayPath('/Users/pau/p/a.md'), '~/p/a.md')
  assert.equal(displayPath('/home/pau/p/a.md', '/home/pau/p'), 'a.md')
})

test('UX-008: el detalle muestra la entrada REAL del paso (código, diff, comando, URL no fiable)', () => {
  assert.deepEqual(chatInput({ name: 'write_file', args: { path: 'a.html', content: 'x' } }), { kind: 'code', lang: 'html', code: 'x' })
  assert.equal(chatInput({ name: 'edit_file', args: { old_string: 'a', new_string: 'b' } }).diff, '- a\n+ b')
  assert.equal(chatInput({ name: 'run_command', args: { command: 'npm test' } }).code, 'npm test')
  assert.equal(chatInput({ name: 'fetch_url', args: { url: 'https://x.y' } }).untrusted, true)
  assert.equal(chatInput({ name: 'x', input: { lang: 'py', code: '1' } }).code, '1')
  assert.deepEqual(clip('abc', 2), { text: 'ab…', cut: true })
})

test('UX-008: modos de vista y atajo Ctrl+O; el texto del asistente no se pliega', () => {
  assert.deepEqual(VIEW_MODES, ['normal', 'thinking', 'verbose', 'summary'])
  assert.equal(nextViewMode('summary'), 'normal')
  const vm = src('stores/viewmode.js')
  assert.match(vm, /e\.ctrlKey && !e\.metaKey/)
  const ag = src('components/AgentSteps.jsx')
  assert.match(ag, /viewMode\(\) !== 'summary'/)
  assert.match(ag, /displayPath\(stepTarget\(s\)\)/)
  assert.match(src('components/SettingsPanel.jsx'), /data-testid="view-mode"/)
})

test('UX-014: los componentes tocados usan el set de iconos y no emojis', () => {
  const ico = src('components/Icon.jsx')
  for (const n of ['warning', 'globe', 'hourglass', 'file', 'thumbsUp', 'thumbsDown']) assert.match(ico, new RegExp(`\\b${n}:`))
  for (const f of ['components/AgentSteps.jsx', 'components/ProgressSteps.jsx', 'components/MessageBubble.jsx', 'components/Chat.jsx']) {
    const s = src(f).replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|\s)\/\/[^\n]*/g, '$1')
    assert.doesNotMatch(s, /[\u{1F300}-\u{1FAFF}\u{23F3}\u{26A0}\u{FE0F}]/u, f)
  }
})
