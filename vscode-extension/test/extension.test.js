'use strict'
const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('fs')
const os = require('os')
const path = require('path')
const { findRuntime } = require('../src/runtime')
const { buildContext, excludedByFilesExclude, ignoredByGitignore } = require('../src/context')
const { ask } = require('../src/client')

const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), 'andr-vsc-'))
const rt = (d, o = {}) => fs.writeFileSync(path.join(d, 'runtime.json'), JSON.stringify({ url: 'http://127.0.0.1:8771', token: 't0k', pid: process.pid, ...o }))

test('descubre el backend por runtime.json', () => {
  const d = tmp(); rt(d)
  assert.deepEqual(findRuntime(d), { url: 'http://127.0.0.1:8771', token: 't0k', pid: process.pid })
})

test('sin token, proceso muerto, sin archivo o fuera de loopback: se rechaza', () => {
  let d = tmp(); rt(d, { token: '' }); assert.throws(() => findRuntime(d), /token/)
  d = tmp(); rt(d, { pid: 2 ** 22 + 12345 }); assert.throws(() => findRuntime(d), /ya no existe/)
  assert.throws(() => findRuntime(tmp()), /no está en marcha/)
  d = tmp(); rt(d, { url: 'http://evil.example:80' }); assert.throws(() => findRuntime(d), /misma máquina/)
  d = tmp(); rt(d, { url: 'https://127.0.0.1:8771' }); assert.throws(() => findRuntime(d), /misma máquina/)
})

test('files.exclude: solo los true; globs con ** y llaves', () => {
  const fe = { '**/node_modules': true, '**/*.{log,tmp}': true, 'dist/**': false }
  assert.ok(excludedByFilesExclude('a/node_modules/x.js', fe))
  assert.ok(excludedByFilesExclude('logs/app.log', fe) && excludedByFilesExclude('x.tmp', fe))
  assert.ok(!excludedByFilesExclude('dist/a.js', fe) && !excludedByFilesExclude('src/a.js', fe))
})

test('.gitignore: patrones, directorios, anclados y negaciones', () => {
  const gi = '# c\nnode_modules/\n*.log\n/build\nsecret/*.txt\n!keep.log\n'
  assert.ok(ignoredByGitignore('node_modules/x/y.js', gi))
  assert.ok(ignoredByGitignore('a/b/app.log', gi))
  assert.ok(!ignoredByGitignore('keep.log', gi))
  assert.ok(ignoredByGitignore('build/out.js', gi) && !ignoredByGitignore('src/build/out.js', gi))
  assert.ok(ignoredByGitignore('secret/a.txt', gi) && !ignoredByGitignore('src/a.txt', gi))
})

test('un archivo excluido NO llega al modelo (ni secretos aunque nadie los excluya)', () => {
  const base = { text: 'x = 1', question: '¿qué hace?' }
  assert.equal(buildContext({ ...base, relPath: 'a/dist/x.js', filesExclude: { '**/dist': true } }).ok, false)
  assert.equal(buildContext({ ...base, relPath: 'tmp/x.js', gitignore: 'tmp/' }).ok, false)
  for (const f of ['.env', 'cfg/.env.local', 'k/id_rsa', 'a/cert.pem', '.npmrc']) assert.equal(buildContext({ ...base, relPath: f }).ok, false, f)
  const ok = buildContext({ ...base, relPath: 'src/a.py', language: 'python' })
  assert.ok(ok.ok && ok.prompt.includes('src/a.py') && ok.prompt.includes('x = 1'))
})

test('recorta por tamaño y la valla no se rompe con ``` dentro del código', () => {
  const r = buildContext({ relPath: 'a.md', text: 'x'.repeat(5000), maxChars: 1000 })
  assert.ok(r.truncated && r.prompt.length < 1300)
  const f = buildContext({ relPath: 'a.md', text: 'a\n```\nb\n```\n' })
  assert.ok(f.prompt.includes('````'))
  assert.equal(buildContext({ relPath: 'a.md', text: '  ' }).ok, false)
  assert.equal(buildContext({ relPath: '', text: 'x' }).ok, false)
})

test('el cliente envía el token y no hace nada sin él', async () => {
  let visto
  const fetchImpl = async (url, o) => { visto = { url, o }; return { ok: true, json: async () => ({ response: 'hola' }) } }
  assert.equal(await ask({ url: 'http://127.0.0.1:1', token: 'T' }, 'hi', { fetchImpl }), 'hola')
  assert.equal(visto.o.headers['X-Andromeda-Token'], 'T')
  assert.equal(JSON.parse(visto.o.body).stream, false)
  visto = null
  await assert.rejects(ask({ url: 'http://127.0.0.1:1', token: '' }, 'hi', { fetchImpl }), /token/)
  assert.equal(visto, null)
  await assert.rejects(ask({ url: 'http://x', token: 'T' }, 'hi', { fetchImpl: async () => ({ ok: false, status: 401, json: async () => ({ detail: 'Token inválido' }) }) }), /Token inválido/)
})

test('package.json: sin telemetría, espacios no confiables no soportados, comandos declarados', () => {
  const pj = require('../package.json')
  assert.equal(pj.capabilities.untrustedWorkspaces.supported, false)
  const cmds = pj.contributes.commands.map(c => c.command)
  assert.deepEqual(cmds.sort(), ['andromeda.askFile', 'andromeda.askSelection', 'andromeda.doctor'])
  assert.ok(!JSON.stringify(pj).match(/telemetry|appinsights/i))
})
