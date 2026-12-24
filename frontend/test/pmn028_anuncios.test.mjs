import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { runMilestones, createAnnouncer, approvalAction, format, focusAfterApproval, MAX_ACTION_CHARS } from '../src/services/announce.js'

const src = (p) => readFileSync(new URL(`../src/${p}`, import.meta.url), 'utf8')
const run = (o = {}) => ({ status: 'running', steps: [], approvals: [], ...o })

test('hitos: inicio, fin, error y cancelación; el texto generado NO produce anuncios', () => {
  assert.deepEqual(runMilestones(run({ status: 'starting' }), run()).map((x) => x.key), ['pmn.sr_run_started'])
  assert.deepEqual(runMilestones(run(), run({ status: 'done', steps: [1, 2] })).map((x) => [x.key, x.vars.n, x.final]), [['pmn.sr_run_done', 2, true]])
  const e = runMilestones(run(), run({ status: 'error' }))[0]
  assert.equal(e.level, 'assertive'); assert.equal(e.key, 'pmn.sr_run_error')
  assert.equal(runMilestones(run(), run({ status: 'cancelled' }))[0].key, 'pmn.sr_run_cancelled')
  // 500 actualizaciones de texto (tokens) → cero anuncios
  let prev = run({ text: '' })
  for (let i = 0; i < 500; i++) { const next = run({ text: 'x'.repeat(i + 1) }); assert.deepEqual(runMilestones(prev, next), []); prev = next }
})

test('progreso: solo cada 5 pasos, no por paso', () => {
  let prev = run(); let n = 0
  for (let i = 1; i <= 23; i++) { const next = run({ steps: new Array(i).fill(0) }); n += runMilestones(prev, next).length; prev = next }
  assert.equal(n, 4)                                                                  // 5, 10, 15, 20
})

test('aprobación: urgente y con la acción exacta; no repite la misma; largo se marca', () => {
  const a = { id: 'a1', name: 'shell', card: { command: 'rm -rf build', destination: { value: '/w/build' } } }
  const r = runMilestones(run(), run({ status: 'waiting_approval', approvals: [a] }))
  assert.equal(r.length, 1); assert.equal(r[0].level, 'assertive'); assert.equal(r[0].vars.action, 'shell: rm -rf build')
  assert.deepEqual(runMilestones(run({ status: 'waiting_approval', approvals: [a] }), run({ status: 'waiting_approval', approvals: [a] })), [])
  const largo = { id: 'a2', name: 'write', card: { command: 'x'.repeat(MAX_ACTION_CHARS + 50) } }
  const l = runMilestones(run(), run({ approvals: [largo] }))[0]
  assert.equal(l.key, 'pmn.sr_approval_long'); assert.equal(l.vars.action.length, MAX_ACTION_CHARS)
  assert.equal(approvalAction({ name: 'net', card: { destination: { value: 'https://x.test' } } }).text, 'net: https://x.test')
  const done = runMilestones(run({ approvals: [a] }), run({ approvals: [] }))
  assert.ok(done.some((x) => x.key === 'pmn.sr_approval_resolved'))
})

test('cadencia: gana el último, lo urgente y lo final pasan al momento', () => {
  let t = 0
  const an = createAnnouncer({ now: () => t, minGapMs: 2500 })
  const p = (n) => ({ level: 'polite', key: 'k', vars: { n } })
  assert.equal(an.push(p(1)).length, 1)
  assert.equal(an.push(p(2)).length, 0); assert.equal(an.push(p(3)).length, 0)
  assert.equal(an.flush().length, 0)
  t = 3000; const f = an.flush(); assert.equal(f.length, 1); assert.equal(f[0].vars.n, 3)
  assert.equal(an.push({ level: 'assertive', key: 'a', vars: {} }).length, 1)
  assert.equal(an.push({ level: 'polite', key: 'fin', vars: {}, final: true }).length, 1)
})

test('format y foco tras resolver la aprobación', () => {
  assert.equal(format('Paso {n} de {m}', { n: 3 }), 'Paso 3 de {m}')
  const body = {}, origin = { isConnected: true, focus() {} }, fb = { focus() {} }
  assert.equal(focusAfterApproval({ origin, active: body, body, fallback: fb }), origin)             // foco perdido → vuelve al origen
  assert.equal(focusAfterApproval({ origin: { isConnected: false, focus() {} }, active: null, body, fallback: fb }), fb)
  assert.equal(focusAfterApproval({ origin, active: { isConnected: true }, body, fallback: fb }), null)   // el foco sigue en algo válido: no se toca
  assert.equal(focusAfterApproval({ origin: null, active: body, body, fallback: null }), null)
})

// ── Marcado (estructura) ─────────────────────────────────────────────────────────────────────────────────────────────
test('LiveRegion: una región polite (status) y una assertive (alert), atómicas, solo para lectores', () => {
  const s = src('components/LiveRegion.jsx')
  assert.match(s, /role="status" aria-live="polite" aria-atomic="true"/); assert.match(s, /role="alert" aria-live="assertive" aria-atomic="true"/)
  assert.match(s, /pmn-sr-only/); assert.doesNotMatch(s, /\.text\b|onToken|chunk/)                   // no se suscribe al texto generado
  assert.match(src('App.jsx'), /<LiveRegion \/>/)
})
test('el texto que se genera sigue sin ser región viva y la tarjeta de aprobación mantiene su rol', () => {
  assert.match(src("components/MessageBubble.jsx"), /md-live" aria-live="off"/)
  assert.match(src('components/AgentSteps.jsx'), /aria-live="polite"/)
  const a = src('components/ApprovalCard.jsx')
  assert.match(a, /role="alertdialog"/); assert.match(a, /aria-label=\{title\(\)\}/); assert.match(a, /t\('ag\.approve_title'\)/)
})
test('cada role="tab" declara aria-selected y cada tabpanel está etiquetado (PmnHub + sidebar)', () => {
  for (const f of ['components/PmnHub.jsx', 'components/Sidebar.jsx']) { const s = src(f); for (const m of s.matchAll(/<button[^>]*role="tab"[^>]*>/g)) assert.match(m[0], /aria-selected/, f) }
  const h = src('components/PmnHub.jsx')
  assert.match(h, /role="tabpanel"[^>]*aria-labelledby/); assert.match(h, /role="dialog" aria-modal="true" aria-label/); assert.match(h, /tabindex=\{tab\(\) === id \? 0 : -1\}/)
  for (const k of ['ArrowRight', 'ArrowLeft', 'Home', 'End']) assert.ok(h.includes(k))
})
test('ningún componente nuevo quita el indicador de foco ni usa outline:none', () => {
  for (const f of ['components/PmnHub.jsx', 'components/LiveRegion.jsx', 'styles/pmn-hub.css', 'styles/pmn-a11y.css']) assert.doesNotMatch(src(f), /outline:\s*none|outline:\s*0\b/, f)
})
test('forced-colors: foco con Highlight, bordes con ButtonText y pestaña activa con colores de sistema', () => {
  const a = src('styles/pmn-a11y.css'), h = src('styles/pmn-hub.css')
  assert.match(a, /forced-colors: active[\s\S]*Highlight/); assert.match(a, /ButtonText/); assert.match(h, /forced-colors: active[\s\S]*HighlightText/)
})
test('no se añaden aria-live nuevos fuera de LiveRegion en los ficheros de esta ficha', () => {
  for (const f of ['components/PmnHub.jsx']) assert.doesNotMatch(src(f), /aria-live/)
  const dir = new URL('../src/components/', import.meta.url)
  assert.ok(readdirSync(dir).includes('LiveRegion.jsx'))
})
