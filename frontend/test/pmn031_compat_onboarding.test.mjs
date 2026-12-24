import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { rendererInfo, probeFeatures, layoutFamily, probeKeyboardLayout, reportText, scrub } from '../src/services/compat.js'
import { createDefaultRegistry } from '../src/services/commands.js'
import { buildSuite, runSuite, suiteMarkdown } from '../src/services/cmdsuite.js'
import { demoRun, demoStep, demoInit, stateRank } from '../src/services/guide.js'

const src = (p) => readFileSync(new URL(`../src/${p}`, import.meta.url), 'utf8')

test('renderer: inferencia por user-agent y marcada como inferida', () => {
  assert.equal(rendererInfo({ userAgent: 'Mozilla/5.0 (Windows NT 10.0) AppleWebKit/537.36 Chrome/131.0 Safari/537.36 Edg/131.0.2903.51' }).engine, 'WebView2/Edge')
  assert.equal(rendererInfo({ userAgent: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.4 Safari/605.1.15' }).engine, 'WKWebView/WebKit')
  assert.equal(rendererInfo({ userAgent: 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36' }).engine, 'Chromium')
  assert.equal(rendererInfo({}).engine, 'unknown'); assert.equal(rendererInfo({}).inferred, true)
})

test('funciones: disponible / denegada / no soportada / sin comprobar según lo que expone el entorno', () => {
  const ls = () => { const m = new Map(); return { setItem: (k, v) => m.set(k, v), removeItem: (k) => m.delete(k) } }
  const ids = (w) => Object.fromEntries(probeFeatures(w).map((x) => [x.id, x.status]))
  const w1 = { Notification: Object.assign(function () {}, { permission: 'denied' }), navigator: { clipboard: { writeText() {}, readText() {} } }, CompositionEvent: function () {}, matchMedia: () => ({ media: '(forced-colors: active)' }), localStorage: ls() }
  const a = ids(w1)
  assert.equal(a.notifications, 'denied'); assert.equal(a.clipboard_write, 'available'); assert.equal(a.clipboard_read, 'unknown'); assert.equal(a.ime_composition, 'available')
  assert.equal(a.forced_colors_query, 'available'); assert.equal(a.keyboard_layout_api, 'unsupported'); assert.equal(a.local_storage, 'available')
  const b = ids({ navigator: {} })
  assert.equal(b.notifications, 'unsupported'); assert.equal(b.clipboard_write, 'unsupported'); assert.equal(b.match_media, 'unsupported'); assert.equal(b.local_storage, 'unsupported')
  assert.equal(ids({ Notification: Object.assign(function () {}, { permission: 'default' }), navigator: {} }).notifications, 'unknown')
  assert.equal(ids({ navigator: {}, localStorage: { setItem() { throw new Error('q') }, removeItem() {} } }).local_storage, 'denied')
  assert.equal(ids({ navigator: {}, matchMedia: () => ({ media: 'not all' }) }).forced_colors_query, 'unsupported')
})

test('layout: familia por tecla física; sin API no se adivina', async () => {
  assert.equal(layoutFamily({ KeyQ: 'a', KeyW: 'z' }), 'azerty'); assert.equal(layoutFamily({ KeyY: 'z', KeyZ: 'y', KeyQ: 'q', KeyW: 'w' }), 'qwertz')
  assert.equal(layoutFamily({ KeyQ: 'q', KeyW: 'w', KeyY: 'y' }), 'qwerty'); assert.equal(layoutFamily(null), 'unknown')
  assert.deepEqual(await probeKeyboardLayout({ language: 'es-ES' }), { supported: false, family: 'unknown', language: 'es-ES' })
  const nav = { language: 'es-ES', keyboard: { getLayoutMap: async () => new Map([['KeyQ', 'q'], ['KeyW', 'w'], ['KeyY', 'y'], ['Backquote', 'º']]) } }
  const r = await probeKeyboardLayout(nav); assert.equal(r.supported, true); assert.equal(r.family, 'qwerty'); assert.equal(r.sample.Backquote, 'º')
  assert.equal((await probeKeyboardLayout({ keyboard: { getLayoutMap: async () => { throw new Error('x') } } })).supported, false)
})

test('informe exportable: saneado y siempre dice que no hay SO real validado', () => {
  const server = { app: { version: '1.2.0' }, runtime: { os: 'Darwin', home: '/Users/pau/x' }, renderer: { engine: 'unknown' }, features: [{ id: 'pywebview', status: 'available', detail: 'token=abcdef123456' }], validated: { real_os: false } }
  const txt = reportText(server, { renderer: { engine: 'WKWebView/WebKit' }, layout: { family: 'qwerty', sample: { KeyQ: 'q' } }, features: [{ id: 'clipboard_write', status: 'available' }] })
  assert.ok(!txt.includes('/Users/pau') && !txt.includes('abcdef123456') && txt.includes('real_os_validated=false') && !txt.includes('sample'))
  assert.equal(scrub('C:\\Users\\Ana\\doc'), '<usuario>\\doc')
})

// ── Suite de conflictos generada desde el registro ──────────────────────────────────────────────────────────────────────────
test('suite desde el registro real: sin conflictos, sin reservadas y sin tecla en aprobaciones', () => {
  const reg = createDefaultRegistry({ platform: 'mac' })
  const res = runSuite(reg)
  assert.ok(res.length >= 30); assert.deepEqual(res.filter((r) => !r.ok).map((r) => `${r.id}:${r.why}`), [])
  assert.match(suiteMarkdown(res), /fallan 0/)
})
test('la suite se regenera sola con un comando nuevo y detecta un conflicto, una reservada y una aprobación con tecla', () => {
  const reg = createDefaultRegistry({ platform: 'windows' })
  const antes = buildSuite(reg).length
  reg.register({ id: 'app.demo.uno', titleKey: 'pal.sc_close', scope: 'app', bindings: ['Primary+Shift+D'] })
  assert.ok(buildSuite(reg).length > antes)
  assert.throws(() => reg.register({ id: 'app.demo.dos', titleKey: 'pal.sc_close', scope: 'app', bindings: ['Primary+Shift+D'] }), /conflicto/)
  assert.throws(() => reg.register({ id: 'app.demo.tres', titleKey: 'pal.sc_close', scope: 'app', bindings: ['Alt+F4'] }))
  assert.throws(() => reg.register({ id: 'app.demo.ok', titleKey: 'pal.sc_close', scope: 'app', kind: 'approval', bindings: ['Primary+Y'] }))
  const bad = runSuite(reg, [{ kind: 'conflicts', platform: 'windows', id: 'x' }]); assert.equal(bad[0].ok, true)
})
test('la suite de IME ejecuta con handler enlazado y no consume durante una composición', () => {
  const reg = createDefaultRegistry({ platform: 'windows' })
  const ime = runSuite(reg).filter((r) => r.kind === 'ime-ignored')
  assert.ok(ime.length >= 3 && ime.every((r) => r.ok))
})

// ── Demo sintética de memoria ───────────────────────────────────────────────────────────────────────────────────────────────
const SCRIPT = [{ op: 'remember', fact: 'v1' }, { op: 'correct', index: 0, fact: 'v2' }, { op: 'ask', mode: 'current' }, { op: 'ask', mode: 'previous' }, { op: 'forget', index: 0 }, { op: 'ask', mode: 'current' }, { op: 'ask', mode: 'previous' }]
test('demo: corrección conserva lo anterior; olvidar borra también la historia; nunca inventa', () => {
  const { frames, state } = demoRun(SCRIPT)
  assert.deepEqual(frames[2].out, { kind: 'answer', fact: 'v2', from: 'current' })
  assert.deepEqual(frames[3].out, { kind: 'answer', fact: 'v1', from: 'previous' })
  assert.deepEqual(frames[5].out, { kind: 'none' }); assert.deepEqual(frames[6].out, { kind: 'none' })
  assert.equal(state.items.length, 0); assert.equal(state.forgotten, 1); assert.equal(JSON.stringify(state).includes('v1'), false)
  assert.deepEqual(demoStep(demoInit(), { op: 'ask', mode: 'current' }).out, { kind: 'none' })
  assert.equal(demoRun(SCRIPT, 2).frames.length, 2)
  assert.equal(stateRank('tested'), 3); assert.equal(stateRank('x'), 0)
})
test('la demo no toca el backend de memoria ni el almacenamiento', () => {
  const g = src('services/guide.js'), h = src('components/PmnHub.jsx')
  assert.doesNotMatch(g, /fetch\(|localStorage|\/api\//)
  assert.doesNotMatch(h, /\/api\/memory|\/api\/settings|PUT|POST|method:/)       // el hub solo lee: GET de diagnóstico
  assert.match(h, /onboarding/); assert.match(h, /pmn\.demo_note/)
})

// ── Textos: espacio de nombres pmn.* con paridad en los seis idiomas ────────────────────────────────────────────────────────
const LANGS = ['es', 'en', 'ca', 'de', 'fr', 'zh']
const keysOf = (l) => new Set([...src(`i18n/pmn/${l}.js`).matchAll(/^\s*'(pmn\.[a-z0-9_]+)'\s*:/gm)].map((m) => m[1]))
test('pmn.*: seis idiomas con las mismas claves, sin vacíos y con las mismas variables {x}', () => {
  const base = keysOf('es'); assert.ok(base.size > 90)
  for (const l of LANGS) { assert.deepEqual([...keysOf(l)].sort(), [...base].sort(), l) }
  const vars = (l, k) => [...(new RegExp(`'${k.replace('.', '\\.')}':\\s*"([^"]*)"`).exec(src(`i18n/pmn/${l}.js`))?.[1] || '').matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join()
  for (const k of base) { assert.ok(vars('es', k) === vars('en', k) && vars('es', k) === vars('zh', k) && vars('es', k) === vars('de', k) && vars('es', k) === vars('fr', k) && vars('es', k) === vars('ca', k), k) }
})
test('toda clave pmn.* usada por los componentes nuevos existe (incluidas las dinámicas)', () => {
  const have = keysOf('es')
  const used = new Set()
  for (const f of ['components/PmnHub.jsx', 'components/LiveRegion.jsx', 'services/announce.js']) for (const m of src(f).matchAll(/'(pmn\.[a-z0-9_]+)'/g)) { if (!m[1].endsWith('_')) used.add(m[1]) }   // los prefijos de claves dinámicas se comprueban abajo
  for (const k of used) assert.ok(have.has(k), k)
  const dyn = [...['isolated', 'global', 'chat', 'coordinate', 'code'].flatMap((g) => [`pmn.ob_goal_${g}`, `pmn.ob_goal_${g}_d`]),
    ...['data', 'review', 'approval', 'suspend'].map((o) => `pmn.ob_o_${o}`), ...['roadmap', 'implemented', 'wired', 'tested'].map((s) => `pmn.st_${s}`),
    ...['memory_review', 'memory_policy', 'commands_keymap', 'power_policy', 'appearance_prefs', 'screen_reader', 'compat_panel', 'coordinator', 'native_menus', 'notifications', 'global_hotkey'].map((f) => `pmn.ft_${f}`),
    ...['available', 'denied', 'unsupported', 'unknown'].map((s) => `pmn.cp_${s}`), ...['start', 'compat', 'look', 'power'].map((t) => `pmn.hub_tab_${t}`),
    'pmn.demo_s_remember', 'pmn.demo_s_correct', 'pmn.demo_s_ask_current', 'pmn.demo_s_ask_previous', 'pmn.demo_s_forget', 'pmn.demo_fact_v1', 'pmn.demo_fact_v2']
  for (const k of dyn) assert.ok(have.has(k), k)
})
test('pmn.hub_title también está en los seis diccionarios principales (titleKey del comando del registro)', () => {
  for (const l of LANGS) assert.match(src(`i18n/${l}.js`), /'pmn\.hub_title':/, l)
  assert.match(src('App.jsx'), /id: 'app\.hub\.open', titleKey: 'pmn\.hub_title'/)
})
