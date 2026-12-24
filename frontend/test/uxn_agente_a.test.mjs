// UX-004 / UX-007 / UX-008 / UX-012 (lote N, agente A): lógica pura de Descubrir, Configuración de LLM, «Ir al paso»,
// reintentar y resaltado. Sin navegador.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { recentContext, parseRoute, formatRoute, sectionKey, listParams } from '../src/services/discover.js'
import { optionsFor, reasonKey, tiersText, LEVELS } from '../src/services/powerlevels.js'
import { highlight, retryPrompt, stepDomId } from '../src/services/stepgroups.js'

const src = (p) => readFileSync(new URL(`../src/${p}`, import.meta.url), 'utf8')

test('UX-004: «Para ti» usa los últimos mensajes del usuario y nunca en incógnito', () => {
  const msgs = [{ role: 'user', content: 'a' }, { role: 'assistant', content: 'b' }, { role: 'user', content: 'sql lenta' }]
  assert.equal(recentContext(msgs), 'a\nsql lenta')
  assert.equal(recentContext(msgs, { incognito: true }), '')
  assert.equal(recentContext(msgs, { n: 1 }), 'sql lenta')
  assert.equal(recentContext(null), '')
})

test('UX-004: rutas profundas ida y vuelta; sección desconocida se rechaza', () => {
  for (const [k, v] of [['skills', { type: 'home' }], ['skills', { type: 'section', id: 'new' }], ['plugins', { type: 'category', id: 'security' }]]) {
    assert.deepEqual(parseRoute(formatRoute(k, v)), { kind: k, view: v })
  }
  assert.equal(parseRoute('#/customize/skills/section/inventada'), null)
  assert.equal(parseRoute('#/__gallery'), null)
})

test('UX-004: sin contadores reales la sección se titula «Destacadas»', () => {
  assert.equal(sectionKey('popular', 'featured'), 'ux.discover.featured')
  assert.equal(sectionKey('popular', 'installs'), 'ux.discover.popular')
  const p = listParams({ kind: 'skills', view: { type: 'section', id: 'for-you' }, context: 'x', incognito: true })
  assert.equal(p.context, '')
})

test('UX-012: el selector solo ofrece Automático y los candidatos permitidos', () => {
  const o = optionsFor({ candidates: [{ model: 'a:1b', tier: 1 }], model: 'z:70b' })
  assert.ok(o[0].auto)
  assert.deepEqual(o.slice(1).map(x => x.value), ['z:70b', 'a:1b'])   // el actual se muestra aunque ya no encaje
  assert.equal(reasonKey('tier'), 'ux.power.r_tier')
  assert.equal(reasonKey('capability:tools'), 'ux.power.r_capability')
  assert.equal(tiersText([2, 3]), 'T2–T3')
  assert.deepEqual(LEVELS, ['low', 'mid', 'high', 'ultra'])
})

test('UX-008: resaltado ligero sin HTML; diff con líneas añadidas y quitadas', () => {
  const js = highlight('const a = "x" // c\nreturn 4', 'js')
  assert.ok(js.some(t => t.k === 'kw' && t.v === 'const') && js.some(t => t.k === 'str') && js.some(t => t.k === 'com') && js.some(t => t.k === 'num'))
  assert.equal(js.map(t => t.v).join(''), 'const a = "x" // c\nreturn 4')            // no se pierde ni un carácter
  const py = highlight('def f():\n  # hola\n  return None', 'py')
  assert.ok(py.some(t => t.k === 'kw' && t.v === 'def') && py.some(t => t.k === 'com'))
  const html = highlight('<p class="x">hola</p>', 'html')
  assert.deepEqual(html.map(t => t.k), ['tag', '', 'tag'])
  const d = highlight('- viejo\n+ nuevo', '', 'diff')
  assert.deepEqual(d.filter(t => t.k).map(t => t.k), ['del', 'add'])
  assert.equal(highlight('<script>', 'txt').length, 1)                               // sin lenguaje: tal cual
})

test('UX-008: reintentar describe el paso y el error con textos i18n', () => {
  const t = (k) => ({ 'ux.steps.retry_msg': 'R {step} / {error}' }[k] || k)
  const m = retryPrompt({ name: 'edit_file', args: { path: 'a.js' }, ok: false, error: 'no encaja' }, t)
  assert.match(m, /^R .+ \/ no encaja$/)
})

test('UI-17: los pasos son texto y el chat conserva los identificadores', () => {
  assert.equal(stepDomId('t1:3'), 'agstep-t1_3')
  const progress = src('components/ProgressSteps.jsx')
  assert.match(progress, /class="sp-step-row" data-step/)
  assert.doesNotMatch(progress, /GOTO_STEP_EVENT|selectStep|sp-it-open|button[^>]+data-step/)
  assert.doesNotMatch(src('components/AgentSteps.jsx'), /GOTO_STEP_EVENT|<button class=.{0,3}ag-step/)
  assert.match(src('components/AgentSteps.jsx'), /id=\{s\.step_id != null \? stepDomId\(s\.step_id\)/)

})

test('UX-007: el raíl ya no usa constantes JS acopladas al CSS', () => {
  const ps = src('components/ProgressSteps.jsx')
  assert.doesNotMatch(ps, /RAIL_X\s*=\s*\d/)
  assert.doesNotMatch(ps, /scrollTop \+ 17/)
  assert.match(ps, /'--rail-x'/)
  assert.match(src('styles/ux-n.css'), /--rail-y:/)
})

test('UX-008: la aparición respeta prefers-reduced-motion', () => {
  assert.match(src('styles/ux-n.css'), /prefers-reduced-motion: reduce\)\s*\{\s*\.ag-reveal \{ animation: none/)
})

test('UX-012: PowerPack solo en la Biblioteca y solo si falta un nivel', () => {
  const mp = src('components/ModelsPanel.jsx')
  assert.match(mp, /<Show when=\{packNeeded\(\)\?\.show\}><PowerPack \/><\/Show>/)
  assert.equal((mp.match(/<PowerPack \/>/g) || []).length, 1)
  assert.match(mp, /<PowerLevels specId=/)
})
