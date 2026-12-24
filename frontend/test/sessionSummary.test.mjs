import { test } from 'node:test'
import assert from 'node:assert/strict'
import { stepLabel, usedFromMessages } from '../src/services/sessionSummary.js'

test('stepLabel: sin plan no hay etiqueta', () => {
  assert.equal(stepLabel({ done: 0, total: 0, current: null }, 'Paso {n} de {m}'), null)
})
test('stepLabel: usa el paso en curso', () => {
  assert.equal(stepLabel({ done: 2, total: 8, current: 3 }, 'Paso {n} de {m}'), 'Paso 3 de 8')
})
test('stepLabel: sin paso en curso muestra el siguiente, sin pasarse del total', () => {
  assert.equal(stepLabel({ done: 2, total: 8, current: null }, '{n}/{m}'), '3/8')
  assert.equal(stepLabel({ done: 8, total: 8, current: null }, '{n}/{m}'), '8/8')
})
test('usedFromMessages: solo lo que se usó de verdad', () => {
  assert.deepEqual(usedFromMessages([]), [])
  const r = usedFromMessages([
    { role: 'user', attachments: { files: [{ name: 'a.pdf' }], images: ['x'] } },
    { role: 'assistant', metadata: { rag_sources: ['d1', 'd2'], memories_used: 3, skill_used: 'resumir' } },
    { role: 'assistant', metadata: { rag_sources: ['d1'] } },
  ])
  assert.deepEqual(r, [
    { kind: 'uploads', count: 2, first: 'a.pdf' }, { kind: 'docs', count: 2, first: 'd1' }, { kind: 'memory', count: 3 }, { kind: 'skill', name: 'resumir' }])
})

test('usedFromMessages suma las herramientas del agente a su familia', () => {
  const r = usedFromMessages([{ role: 'assistant', metadata: { agent_steps: [
    { kind: 'web' }, { kind: 'web' }, { kind: 'files' }, { kind: 'write' }, { kind: 'memory' }, { kind: 'plan' }] } }])
  assert.deepEqual(r, [{ kind: 'memory', count: 1 }, { kind: 'web', count: 2 }, { kind: 'tools', count: 2 }])
})

test('ya no se fabrican pasos fijos: la función de pasos «derivados» no existe', async () => {
  const m = await import('../src/services/sessionSummary.js')
  assert.equal(m.deriveChatSteps, undefined)
})

import { outputsFromMessages as _outs, usedFromMessages as _used } from '../src/services/sessionSummary.js'
const _usedN = (m) => _used(m, (id) => (id === 'p1' ? 'Mi proyecto' : ''))
import test2 from 'node:test'
import assert2 from 'node:assert/strict'

test2('outputsFromMessages: archivos creados por la IA, sin repetir ruta, ignora fallos y mkdir', () => {
  const o = _outs([
    { metadata: { file_actions: [{ action: 'write', ok: true, path: 'src/a.py' }, { action: 'mkdir', ok: true, path: 'src' }, { action: 'write', ok: false, path: 'x.txt' }] } },
    { metadata: { file_actions: [{ action: 'write', ok: true, path: 'src/a.py' }, { action: 'write', ok: true, path: 'notes.md' }] } },
  ])
  assert2.deepEqual(o.map(x => x.path), ['src/a.py', 'notes.md'])
  assert2.equal(o[0].version, 2); assert2.equal(o[0].ext, 'py'); assert2.equal(o[1].name, 'notes.md')
})

test2('usedFromMessages: webs leídas, proyecto con NOMBRE (no hash), el perfil NO cuenta como consulta, adjuntos', () => {
  const u = _usedN([
    { attachments: { files: [{ name: 'informe.pdf' }], images: [] } },
    { metadata: { web_used: true, web_sources: [{ url: 'https://a.es/1', title: 'A' }, { url: 'https://b.es/2', title: 'B' }], memory_profile: true, project_used: 'p1' } },
    { metadata: { web_sources: [{ url: 'https://a.es/1', title: 'A' }] } },
  ])
  const by = Object.fromEntries(u.map(x => [x.kind, x]))
  assert2.equal(by.uploads.count, 1); assert2.equal(by.uploads.first, 'informe.pdf')
  assert2.equal(by.web.count, 2); assert2.equal(by.web.sources.length, 2)
  assert2.equal(by.memory, undefined, 'el perfil de memoria siempre va en el prompt: no es una consulta')
  assert2.equal(by.project.name, 'Mi proyecto', 'se muestra el nombre, nunca el id')
  assert2.equal(_used([{ metadata: { project_used: 'a1b2c3d4e5f6' } }]).find(x => x.kind === 'project').name, '', 'sin nombre resoluble no se enseña el hash')
  assert2.equal(_used([{ metadata: { memories_used: 2 } }]).find(x => x.kind === 'memory').count, 2, 'sí cuenta lo recuperado de verdad')
})

test2('usedFromMessages: imagen adjunta cuenta como subida y web_used sin fuentes suma una', () => {
  const u = _used([{ attachments: { files: [], images: [{ name: 'foto.png' }] } }, { metadata: { web_used: true } }])
  assert2.equal(u.find(x => x.kind === 'uploads').first, 'foto.png')
  assert2.equal(u.find(x => x.kind === 'web').count, 1)
})


// PMN-016
import { resumeSections, resumeIsStale } from '../src/services/sessionSummary.js'
test('resumeSections omite secciones vacías y ordena bloqueos primero', () => {
  const s = resumeSections({ blockers: [{ ref: 'run:a#2' }], changes: [{ ref: 'run:a#2' }], artifacts: [], decisions: [] })
  assert.deepEqual(s.map(x => x.key), ['blockers', 'changes'])
  assert.deepEqual(resumeSections(null), [])
})
test('resumeIsStale detecta eventos nuevos y runs nuevos', () => {
  const b = { marks: { a: 3 } }
  assert.equal(resumeIsStale(b, { a: 3 }), false)
  assert.equal(resumeIsStale(b, { a: 4 }), true)
  assert.equal(resumeIsStale(b, { a: 3, z: 1 }), true)
})
