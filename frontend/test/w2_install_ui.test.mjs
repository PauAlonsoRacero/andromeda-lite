// W2 (8-dic) · InstallPlan / InstalledPanel / InstallHost: lógica pura (nonce de un solo uso, entorno, parseo) y contratos del código fuente
// (sin DOM: node --test). Las llamadas HTTP reales se prueban en tests/test_w2_install_cableado.py.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { approvalBody, canApprove, envInfo, parseComponents } from '../src/services/installPlan.js'
import { viewRows, usageState, savings, fmtTokens } from '../src/services/installed.js'

const src = (f) => readFileSync(new URL(`../src/${f}`, import.meta.url), 'utf8')
const plan = (o = {}) => ({ id: 'p-1', status: 'planned', fingerprint: 'f', nonce: 'n', approvals_required: { dangerous_tools: [] }, ...o })

test('sin nonce no se puede aprobar; el cuerpo de aprobación lo lleva junto a la huella y confirm', () => {
  assert.equal(canApprove(plan(), []), true)
  assert.equal(canApprove(plan({ nonce: undefined }), []), false)
  assert.deepEqual(approvalBody(plan(), ['a:Bash']), { fingerprint: 'f', nonce: 'n', dangerous: ['a:Bash'], confirm: true })
})

test('envInfo y parseComponents toleran basura', () => {
  assert.deepEqual(envInfo(null), { text: '', mismatches: [] })
  assert.deepEqual(envInfo({ install_env: { text: 'Se instala para: Linux', path_mismatches: ['x'] } }), { text: 'Se instala para: Linux', mismatches: ['x'] })
  assert.equal(parseComponents('{no').error, 'json')
  assert.equal(parseComponents('[]').error, 'shape')
  assert.equal(parseComponents('[1]').error, 'shape')
  assert.equal(parseComponents('{"components":[{"id":"a"}]}').components.length, 1)
  assert.equal(parseComponents('[{"id":"a"}]').ok, true)
})

test('InstalledPanel: filas por coste, «sin uso» solo con datos de uso, ahorro solo de lo activo', () => {
  const rep = { unused_days: 30, plugins: [
    { id: 'b', enabled: true, tokens_always: 10, usage_known: true, last_used: null, unused: true },
    { id: 'a', enabled: true, tokens_always: 50, usage_known: false },
    { id: 'c', enabled: false, tokens_always: 99, usage_known: true, last_used: 1, days_since_use: 40 }] }
  assert.deepEqual(viewRows(rep).map((r) => r.id), ['c', 'a', 'b'])
  assert.deepEqual(viewRows(rep, { onlyUnused: true }).map((r) => r.id), ['c', 'b'])
  assert.equal(usageState(rep.plugins[1], 30), 'unknown')
  assert.equal(savings(viewRows(rep, { onlyUnused: true })), 10)
  assert.equal(fmtTokens(null), '—')
})

test('contratos del código: InstallPlan muestra el entorno, bloquea con rutas incoherentes y no usa HTML crudo', () => {
  const s = src('components/InstallPlan.jsx')
  assert.match(s, /envInfo\(props\.plan\)\.mismatches\.length > 0/)
  assert.match(s, /data-testid="install-env"/)
  assert.doesNotMatch(s, /innerHTML|dangerouslySetInnerHTML/)
})

test('InstallHost solo orquesta: aprueba con la API (nonce) y la lista se refresca; InstalledPanel no desinstala', () => {
  const h = src('components/InstallHost.jsx')
  assert.match(h, /approvePlan\(plan\(\), dangerous\)/)
  assert.doesNotMatch(h, /innerHTML|dangerouslySetInnerHTML|fetch\(/)
  const i = src('components/InstalledPanel.jsx')
  assert.doesNotMatch(i, /axios\.(delete|put)|dry_run:\s*false/)
})

test('montaje en Ajustes: pestaña «Instalado» en Experimentos con carga perezosa de ambos componentes', () => {
  const s = src('components/SettingsPanel.jsx')
  assert.match(s, /lazy\(\(\) => import\('\.\/InstalledPanel\.jsx'\)\)/)
  assert.match(s, /lazy\(\(\) => import\('\.\/InstallHost\.jsx'\)\)/)
  assert.match(s, /\['installed', 'pmn\.ins_title'\]/)
  assert.match(s, /tab\(\) === 'installed'/)
})

test('textos: todas las claves pmn usadas por los tres componentes existen en los 6 idiomas', () => {
  const used = new Set()
  for (const f of ['InstallPlan', 'InstalledPanel', 'InstallHost']) {
    const s = src(`components/${f}.jsx`)
    for (const m of s.matchAll(/tp\(['"`](pmn\.[a-zA-Z_]+)['"`]\)/g)) used.add(m[1])
    const pre = f === 'InstallPlan' ? 'ip_' : f === 'InstallHost' ? 'ih_' : null
    if (pre) for (const m of s.matchAll(/\bt\(['"`]([a-zA-Z_]+)['"`]\)/g)) used.add(`pmn.${pre}${m[1]}`)
  }
  for (const k of ['pmn.ih_bad_json', 'pmn.ih_bad_shape']) used.add(k)            // `t(`bad_${error}`)` es dinámica
  assert.ok(used.size > 30)
  for (const l of ['es', 'en', 'ca', 'de', 'fr', 'zh']) {
    const d = readFileSync(new URL(`../src/i18n/pmn/${l}.js`, import.meta.url), 'utf8')
    for (const k of used) assert.match(d, new RegExp(`'${k.replace('.', '\\.')}':\\s*"`), `${l}:${k}`)
    assert.equal(new Set([...d.matchAll(/'(pmn\.i[ph]_[a-zA-Z_]+)':/g)].map((m) => m[1])).size, [...d.matchAll(/'(pmn\.i[ph]_[a-zA-Z_]+)':/g)].length, `duplicadas ${l}`)
  }
})
