// PMN-009: modelo puro del inspector de contexto y del editor de instrucciones (sin DOM ni red).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { INSTR_TEMPLATE, applyTemplate, contextRows, contextWarnings, contextTokens, analysisSummary, layerKey, reasonKey } from '../src/services/projectview.js'
import { LANG_IDS, localeBody } from './_i18n_text.mjs'

const comp = readFileSync(new URL('../src/components/ProjectContext.jsx', import.meta.url), 'utf8')
const panel = readFileSync(new URL('../src/components/ProjectsPanel.jsx', import.meta.url), 'utf8')

const PV = {
  sections: [
    { layer: 'project_memory', rank: 6, source: 'memory.md', included: true, truncated: false, tokens: 50, data_only: true, text: '', text_hidden: true },
    { layer: 'workspace_file', rank: 2, source: 'ANDROMEDA.md', included: false, truncated: false, tokens: 0, reason: 'folder_untrusted', text: '' },
    { layer: 'project_instructions', rank: 1, source: 'project.json#r3', included: true, truncated: false, tokens: 120, text: 'x' },
    { layer: 'imported_conventions', rank: 5, source: 'conventions.json', included: true, truncated: true, tokens: 80, text: 'y' },
  ],
  snapshot: { warnings: ['grants_ignored', 'truncated', 'critical_restrictions_not_delivered', 'desconocido'] },
}

test('contextRows: orden por precedencia y estado incluida/excluida/recortada', () => {
  const r = contextRows(PV)
  assert.deepEqual(r.map((x) => x.layer), ['project_instructions', 'workspace_file', 'imported_conventions', 'project_memory'])
  assert.deepEqual(r.map((x) => x.status), ['included', 'excluded', 'truncated', 'included'])
  assert.equal(r[1].reasonKey, 'pmn.reason_folder_untrusted')
  assert.equal(r[3].textHidden, true)
})

test('contextTokens: suma lo incluido y no cuenta la memoria (dato) ni lo excluido', () => {
  assert.equal(contextTokens(PV), 200)
})

test('contextWarnings: lo crítico primero, ignora avisos desconocidos', () => {
  const w = contextWarnings(PV)
  assert.deepEqual(w.map((x) => x.id), ['critical', 'truncated', 'grants'])
  assert.equal(w[0].level, 'critical')
})

test('entradas vacías o raras no rompen', () => {
  assert.deepEqual(contextRows(null), [])
  assert.deepEqual(contextWarnings({}), [])
  assert.equal(contextTokens(undefined), 0)
  assert.equal(layerKey('inventada'), null)
  assert.equal(reasonKey('x'), null)
  assert.equal(analysisSummary(null).canSave, true)
})

test('plantilla: se inserta en vacío y NUNCA pisa lo escrito', () => {
  assert.equal(applyTemplate(''), INSTR_TEMPLATE)
  assert.equal(applyTemplate('   \n'), INSTR_TEMPLATE)
  assert.equal(applyTemplate('Mi texto'), 'Mi texto')
  for (const s of ['Objetivo', 'Criterios de entrega', 'Estilo', 'Verificación', 'Límites']) assert.ok(INSTR_TEMPLATE.includes(s))
})

test('analysisSummary: conflicto de revisión o pasarse de 20000 impiden guardar a ciegas', () => {
  assert.equal(analysisSummary({ conflict: true }).canSave, false)
  assert.equal(analysisSummary({ over_limit: true }).canSave, false)
  const s = analysisSummary({ critical_lines: ['a', 'b'], conflicts: [1], grants_ignored: [1, 2], suggested_rules: [{ text: 'a' }] })
  assert.deepEqual([s.critical, s.conflicts, s.grants, s.suggested.length, s.canSave], [2, 1, 2, 1, true])
})

test('el componente es de solo lectura: solo POST a analyze y context-preview, sin guardar ni conceder', () => {
  assert.match(comp, /\/instructions\/analyze/)
  assert.match(comp, /\/context-preview/)
  assert.doesNotMatch(comp, /method: 'PUT'|method: 'DELETE'|\/api\/rules|\/api\/policies/)
  assert.match(panel, /<ProjectContext /)
})

test('accesible por teclado: botones y selector nativos con etiqueta; avisos críticos con role=alert', () => {
  assert.match(comp, /<select[^>]*aria-label=\{t\('pmn\.mode'\)\}/)
  assert.ok((comp.match(/<button /g) || []).length >= 3)
  assert.match(comp, /role=\{w\.level === 'critical' \? 'alert' : 'status'\}/)
  assert.match(comp, /<pre class="pj-diff" tabindex="0"/)
})

test('i18n: todas las claves pmn.* usadas existen en los 6 idiomas', () => {
  const usadas = new Set([...comp.matchAll(/t\('(pmn\.[a-z_]+)'\)/g)].map((m) => m[1]))
  const dinamicas = ['st_included', 'st_excluded', 'st_truncated', 'warn_critical', 'warn_conflicts', 'warn_grants', 'warn_stale', 'warn_budget', 'warn_truncated',
    'layer_security_policy', 'layer_project_instructions', 'layer_workspace_file', 'layer_scoped_rules', 'layer_user_global', 'layer_imported_conventions', 'layer_project_memory',
    'reason_folder_untrusted', 'reason_chat_no_carga_andromeda_md', 'reason_solo_al_tocar_archivos_que_coinciden', 'reason_duplicate_agents_md']
  for (const d of dinamicas) usadas.add(`pmn.${d}`)
  assert.ok(usadas.size > 25)
  for (const id of LANG_IDS) {
    const body = localeBody(id)
    for (const k of usadas) assert.ok(body.includes(`'${k}':`), `${id}: ${k}`)
  }
})
