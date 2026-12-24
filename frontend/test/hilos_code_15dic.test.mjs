// HILOS-CODE (15-dic): lógica pura de los hilos de Andromeda Code y de los perfiles de entorno.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { sortThreads, attentionCount, needsYou, parseChecklist, speaker, decisionState, pollMs, titleFrom, createBody, errKey, stateKey } from '../src/services/threads.js'
import { profileForm, profileBody, envpErr, envProfileOption } from '../src/services/envProfiles.js'
import { codeJobOptions } from '../src/widgets/codeMode.js'
import { visibleTabs, PANEL_TABS } from '../src/services/codeLayout.js'

test('orden: lo que te necesita primero y lo resuelto al final', () => {
  const l = sortThreads([{ id: 'a', state: 'working', updated: 3 }, { id: 'b', state: 'done', resolved: true, updated: 9 },
                         { id: 'c', state: 'blocked', updated: 1 }, { id: 'd', state: 'review_ready', updated: 2 }])
  assert.deepEqual(l.map(x => x.id), ['c', 'd', 'a', 'b'])
  assert.equal(attentionCount(l), 2)
  assert.equal(needsYou({ state: 'working', reminder_due: true }), true)
  assert.equal(needsYou({ state: 'blocked', resolved: true }), false)
  assert.equal(stateKey('raro'), 'thr.st_queued')
})

test('lista de pasos con cabecera y estados', () => {
  const c = parseChecklist('Arreglar login\n\n✓ leer\n✱ escribir test\n○ arreglar')
  assert.equal(c.title, 'Arreglar login')
  assert.deepEqual(c.steps.map(s => s.state), ['done', 'current', 'pending'])
})

test('quién habla: otro agente nunca se muestra como tú', () => {
  assert.equal(speaker({ author: 'user' }), 'you')
  assert.equal(speaker({ author: 'coordinator' }), 'relay')
  assert.equal(speaker({ author: 'thread' }), 'relay')
  assert.equal(speaker({ author: 'agent', kind: 'decision' }), 'decision')
  assert.equal(speaker({ author: 'system', kind: 'error' }), 'error')
  assert.equal(decisionState({ data: { chosen: 0 } }), 'answered')
  assert.equal(decisionState({ data: { chosen: null, withdrawn: true } }), 'withdrawn')
  assert.equal(decisionState({ data: { chosen: null } }), 'open')
})

test('crear un hilo hereda carpeta, modelo y opciones de la sesión', () => {
  assert.equal(titleFrom('arreglar el botón de exportar en safari, por favor.'), 'Arreglar el botón de exportar en')
  const b = createBody({ folderId: 'f1', task: ' Haz X ', model: 'm', opts: { permission_mode: 'ask' } })
  assert.deepEqual(b, { folder_id: 'f1', task: 'Haz X', title: 'Haz X', model: 'm', parent: '', opts: { permission_mode: 'ask' } })
  assert.equal(pollMs({ state: 'working' }) < pollMs({ state: 'done' }), true)
  assert.equal(errKey({ error_key: 'thr.e_busy' }), 'thr.e_busy')
  assert.equal(errKey({ error_key: 'otra.cosa' }), 'thr.e_generic')
})

test('perfiles de entorno: formulario, cuerpo, errores y opción del trabajo', () => {
  const f = profileForm({ name: 'dev', runtime: 'local', network: 'off', vars: { NODE_ENV: 'test' }, setup: ['npm ci'] })
  assert.deepEqual(profileBody(f), { runtime: 'local', network: 'off', vars: 'NODE_ENV=test', setup: 'npm ci' })
  assert.equal(profileForm(null).isNew, true)
  assert.equal(envpErr({ error_key: 'envp.e_secret_var', detail: 'API_KEY' }, (k) => k), 'envp.e_secret_var (API_KEY)')
  assert.deepEqual(envProfileOption({ envProfile: 'dev' }), { env_profile: 'dev' })
  assert.deepEqual(envProfileOption({ envProfile: 'Mal Nombre' }), {})
  assert.equal(codeJobOptions({ on: true, folderId: 'f', envProfile: 'dev' }).env_profile, 'dev')
  assert.equal('env_profile' in codeJobOptions({ on: true, folderId: 'f' }), false)
})

test('la pestaña Hilos se abre sola cuando un hilo te necesita', () => {
  assert.ok(PANEL_TABS.includes('threads'))
  assert.ok(visibleTabs({ folderId: 'f', threads: 1 }).includes('threads'))
  assert.ok(!visibleTabs({ folderId: 'f', threads: 0 }).includes('threads'))
})

test('las textos del panel salen de i18n y las aprobaciones van por la ruta de siempre', () => {
  const src = readFileSync(new URL('../src/components/ThreadView.jsx', import.meta.url), 'utf8')
  assert.match(src, /\/api\/agent\/jobs\/\$\{encodeURIComponent\(run\(\)\.jobId\)\}\/approve/)
  assert.match(src, /t\('thr\.relay_note'\)/)
  const ep = readFileSync(new URL('../src/components/EnvProfiles.jsx', import.meta.url), 'utf8')
  assert.match(ep, /confirm: true/)
})
