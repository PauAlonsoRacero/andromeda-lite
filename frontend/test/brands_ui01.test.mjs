import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { brandPath, hasBrand, monogram, connState } from '../src/services/brands.js'

const yaml = fs.readFileSync(new URL('../../config/mcp_servers.yaml', import.meta.url), 'utf8')
const cliIds = fs.readdirSync(new URL('../../config/cli_profiles/', import.meta.url)).map(f => f.replace(/\.yaml$/, ''))
const mcpIds = [...yaml.matchAll(/^  ([a-z0-9-]+):\s*$/gm)].map(m => m[1])

test('UI-01: el catálogo se ha leído (conectores y CLI)', () => {
  assert.ok(mcpIds.length >= 30, mcpIds.length)
  assert.ok(cliIds.length >= 8, cliIds.length)
})
test('UI-01: la mayoría de marcas trae logo local y el trazado es un path SVG', () => {
  const con = [...mcpIds, ...cliIds].filter(hasBrand)
  assert.ok(con.length >= 25, con.length)
  for (const id of con) assert.match(brandPath(id), /^[Mm][\d.\-\s,]/, id)
})
test('UI-01: las marcas sin logo caen en monograma, nunca en vacío', () => {
  assert.equal(brandPath('no-existe'), null)
  assert.equal(monogram('Monday'), 'MO')
  assert.equal(monogram('Microsoft Learn'), 'ML')
  assert.equal(monogram(''), '?')
})
test('UI-01: el estado visible distingue apagado, conectado, acción y error', () => {
  assert.equal(connState({ enabled: false }), 'off')
  assert.equal(connState({ enabled: true, connected: true }), 'on')
  assert.equal(connState({ enabled: true, connected: false, status: 'error' }), 'error')
  assert.equal(connState({ enabled: true, connected: false, status: 'requiere_clave' }), 'action')
})
test('UI-01: los logos no se piden a la red (sin URL externa en el JSON ni en BrandIcon)', () => {
  const j = fs.readFileSync(new URL('../src/data/brands.json', import.meta.url), 'utf8')
  const c = fs.readFileSync(new URL('../src/components/BrandIcon.jsx', import.meta.url), 'utf8')
  assert.doesNotMatch(j.replace(/xmlns[^"]*"[^"]*"/g, ''), /https?:\/\//)
  assert.doesNotMatch(c, /https?:\/\/|<img/)
})
