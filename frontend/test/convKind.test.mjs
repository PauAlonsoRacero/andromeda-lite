import test from 'node:test'
import assert from 'node:assert/strict'
import { kindOf, filterByKind, convertPlan, applyConvert, normalizeCode } from '../src/services/convKind.js'

const chat = { id: 'a', title: 'x', messages: [{ role: 'user', content: 'hola' }] }
const code = { id: 'b', kind: 'code', code: { folderId: 'f1', permission: 'plan' }, messages: [] }

test('kindOf y filterByKind: lo antiguo sin tipo es chat normal', () => {
  assert.equal(kindOf(chat), 'chat'); assert.equal(kindOf(code), 'code'); assert.equal(kindOf(null), 'chat')
  assert.deepEqual(filterByKind([chat, code], 'code').map(c => c.id), ['b'])
  assert.deepEqual(filterByKind([chat, code], 'chat').map(c => c.id), ['a'])
})
test('convertPlan: no procede al mismo tipo; a Code pide carpeta; a Chat avisa del deshacer', () => {
  assert.equal(convertPlan(chat, 'chat').ok, false)
  const p = convertPlan(chat, 'code')
  assert.ok(p.ok && p.needsFolder && p.keys.includes('c_to_code_folder'))
  assert.ok(convertPlan(code, 'chat').keys.includes('c_to_chat_undo'))
  assert.ok(convertPlan({ ...chat, projectId: 'p' }, 'code').keys.includes('c_to_code_project'))
})
test('applyConvert chat→code: exige carpeta, conserva mensajes y suelta el proyecto', () => {
  assert.throws(() => applyConvert(chat, 'code', {}), /code_needs_folder/)
  const c = applyConvert({ ...chat, projectId: 'p' }, 'code', { folderId: 'f9', permission: 'ask' })
  assert.equal(c.kind, 'code'); assert.equal(c.code.folderId, 'f9'); assert.equal(c.projectId, undefined); assert.equal(c.prevProjectId, 'p')
  assert.deepEqual(c.messages, chat.messages)
})
test('applyConvert code→chat y vuelta: recuerda la carpeta y no muta el original', () => {
  const back = applyConvert(code, 'chat')
  assert.equal(kindOf(back), 'chat'); assert.equal(back.code, undefined); assert.equal(back.prevCode.folderId, 'f1')
  assert.equal(code.kind, 'code')
  const again = applyConvert(back, 'code')            // sin pedir carpeta: usa la anterior
  assert.equal(again.code.folderId, 'f1'); assert.equal(again.code.permission, 'plan')
  assert.equal(convertPlan(back, 'code').needsFolder, false)
})
test('normalizeCode da valores por defecto seguros', () => {
  assert.deepEqual(normalizeCode({}), { folderId: '', profile: '', permission: 'ask', projectMcp: false })
})

test('el entorno de Code se conserva por hilo, incluido al restaurar la carpeta', () => {
  const cfg = normalizeCode({folderId:'f',env:'mi-entorno',envProfile:'dev'})
  assert.equal(cfg.env,'mi-entorno')
  assert.equal(cfg.envProfile,'dev')
  assert.equal(normalizeCode({folderId:'g'}).env,undefined)
})
