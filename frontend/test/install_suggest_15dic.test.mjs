// 15-dic: propuesta de instalación — lógica pura de services/installSuggest.js y el evento del agente.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { normalize, whyText, accept, ACTIONS } from '../src/services/installSuggest.js'
import { emptyRun, applyEvents } from '../src/services/agentRun.js'

const t = (k) => ({ 'pmn.isg_why_named': 'mencionas {x}', 'pmn.isg_why_host': 'fue a {x}', 'pmn.isg_why_terms': 'coincide: {x}', 'pmn.isg_why_tool': 'falta {x}' })[k] || k

test('normalize descarta lo que no es una propuesta válida y fija la acción por tipo', () => {
  assert.equal(normalize(null), null)
  assert.equal(normalize({ kind: 'otro', ref: 'x' }), null)
  assert.equal(normalize({ kind: 'plugin', ref: '' }), null)
  const s = normalize({ kind: 'mcp', ref: 'src::a/b', name: 'B', action: 'enable' })
  assert.equal(s.action, 'review')                 // la acción la decide el tipo, no el servidor
  assert.equal(s.id, 'mcp:src::a/b')
  assert.deepEqual(ACTIONS, { plugin: 'enable', mcp: 'review', skill: 'use' })
})

test('whyText prioriza mención y dominio sobre palabras sueltas', () => {
  assert.equal(whyText({ why: { named: 'github', terms: ['issues'] } }, t), 'mencionas github')
  assert.equal(whyText({ why: { host: 'api.github.com' } }, t), 'fue a api.github.com')
  assert.equal(whyText({ why: { terms: ['a', 'b'] } }, t), 'coincide: a, b')
  assert.equal(whyText({ why: {} }, t), '')
})

test('aceptar un plugin lo activa con la ruta de siempre; una skill solo escribe /nombre', async () => {
  const calls = []
  const post = async (u, b) => { calls.push([u, b]); return { success: true } }
  let escrito = ''
  assert.deepEqual(await accept(normalize({ kind: 'skill', ref: 'acta-formal' }), post, { onUseSkill: (x) => { escrito = x } }), { ok: true, key: 'pmn.isg_done_skill' })
  assert.equal(escrito, '/acta-formal ')
  assert.equal(calls.length, 0)                    // una skill no llama a nada
  const r = await accept(normalize({ kind: 'plugin', ref: 'github' }), post)
  assert.equal(r.ok, true)
  assert.deepEqual(calls[0], ['/api/plugins/github', { enabled: true }])
})

test('aceptar un MCP pasa por revisión y se instala con el perfil recomendado (desactivado)', async () => {
  const calls = []
  const post = async (u, b) => {
    calls.push([u, b])
    if (u.endsWith('/review')) return { review_token: 'tok', recommended_isolation: { profile: 'red-limitada', domains: ['mcp.notion.com'] } }
    return { id: 'imp-catalog-x', enabled: false }
  }
  const r = await accept(normalize({ kind: 'mcp', ref: 'andromeda-directorio::claude-directory/notion' }), post)
  assert.equal(r.ok, true)
  assert.deepEqual(calls[0], ['/api/mcp/catalog/review', { source: 'andromeda-directorio', id: 'claude-directory/notion' }])
  assert.deepEqual(calls[1][1], { source: 'andromeda-directorio', id: 'claude-directory/notion', review_token: 'tok', profile: 'red-limitada', domains: ['mcp.notion.com'] })
})

test('sin token de revisión no se instala nada', async () => {
  const calls = []
  const r = await accept(normalize({ kind: 'mcp', ref: 'a::b/c' }), async (u, b) => { calls.push(u); return { error: 'x' } })
  assert.equal(r.ok, false)
  assert.equal(calls.length, 1)
})

test('el evento install_suggested del agente queda en la ejecución', () => {
  const r = applyEvents(emptyRun(), [{ type: 'install_suggested', id: 'plugin:github', kind: 'plugin', ref: 'github', name: 'GitHub', why: { named: 'github' } }], 1)
  assert.equal(r.install.ref, 'github')
  assert.equal(normalize(r.install).action, 'enable')
})

test('los 6 idiomas tienen los textos de la ventana', () => {
  const keys = ['title_plugin', 'title_mcp', 'title_skill', 'do_enable', 'do_review', 'do_use', 'later', 'never', 'done_mcp', 'err']
  for (const l of ['es', 'en', 'de', 'zh', 'fr', 'ca']) {
    const src = readFileSync(new URL(`../src/i18n/pmn/${l}.js`, import.meta.url), 'utf8')
    for (const k of keys) assert.ok(src.includes(`'pmn.isg_${k}'`), `${l}: falta pmn.isg_${k}`)
  }
})
