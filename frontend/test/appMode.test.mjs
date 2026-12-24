import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { normMode, modeHome, projectMode, filterProjects, artifactMode, filterArtifacts, tagArtifacts } from '../src/stores/appMode.js'

test('modo: normalización y página de inicio', () => {
  assert.equal(normMode('code'), 'code'); assert.equal(normMode('x'), 'chat'); assert.equal(normMode(undefined), 'chat')
  assert.equal(modeHome('code'), 'code'); assert.equal(modeHome('chat'), 'chat')
})

test('proyectos separados por modo (los antiguos son de Chat)', () => {
  const ps = [{ id: 1 }, { id: 2, mode: 'code' }, { id: 3, mode: 'chat' }]
  assert.equal(projectMode(ps[0]), 'chat')
  assert.deepEqual(filterProjects(ps, 'code').map(p => p.id), [2])
  assert.deepEqual(filterProjects(ps, 'chat').map(p => p.id), [1, 3])
})

test('artefactos separados por modo con el registro de rutas', () => {
  const map = tagArtifacts({}, ['web/a.html', 'src/x.py'], 'code')
  assert.equal(artifactMode('src/x.py', map), 'code'); assert.equal(artifactMode('otro.md', map), 'chat')
  const arts = [{ path: 'web/a.html' }, { path: 'otro.md' }]
  assert.deepEqual(filterArtifacts(arts, 'code', map).map(a => a.path), ['web/a.html'])
  assert.deepEqual(filterArtifacts(arts, 'chat', map).map(a => a.path), ['otro.md'])
  assert.deepEqual(tagArtifacts(map, ['web/a.html'], 'chat')['web/a.html'], 'chat')        // sin mutar el original
  assert.equal(map['web/a.html'], 'code')
})

test('la barra lateral no deduce el modo de la página (antes Proyectos te sacaba de Code)', () => {
  const sb = readFileSync(new URL('../src/components/Sidebar.jsx', import.meta.url), 'utf8')
  assert.ok(!/props\.activeTab\(\) === 'code' \? 'code' : 'chat'/.test(sb), 'el modo vuelve a depender de la pestaña')
  assert.ok(sb.includes('const mode = appMode'))
  const code = sb.slice(sb.indexOf('const NAV = () =>'), sb.indexOf('const MORE'))
  assert.ok(code.includes('PROJECTS_ITEM') && !code.includes('CODEX_ITEM'))
})
