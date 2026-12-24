import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { matchCommands, helpText, isMcpPrompt, mcpInitialValues, mcpMissing, mcpCanSubmit, mcpRequestBody, mcpDraftText } from '../src/services/slash.js'

const P = { name: 'mcp__fp__resumir', kind: 'mcp_prompt', source: 'mcp', description: 'Resume', server: 'fp', prompt: 'resumir', trusted: false,
  arguments: [{ name: 'texto', required: true }, { name: 'estilo', required: false }] }
const T = { ...P, trusted: true }

test('matchCommands: acepta guiones bajos y pone los prompts MCP después de integrados y skills', () => {
  const cmds = [P, { name: 'mcp-skill', source: 'skill', aliases: [], description: 's' }, { name: 'mcp-b', source: 'builtin', aliases: [], description: 'b' }]
  assert.deepEqual(matchCommands(cmds, '/mcp').map(c => c.name), ['mcp-b', 'mcp-skill', 'mcp__fp__resumir'])
  assert.deepEqual(matchCommands(cmds, '/mcp__fp').map(c => c.name), ['mcp__fp__resumir'])
})

test('helpText marca los prompts MCP', () => {
  assert.match(helpText([P]), /^\/mcp__fp__resumir \[MCP\] — Resume$/)
})

test('formulario: valores iniciales, obligatorios y confirmación de servidor no verificado', () => {
  assert.equal(isMcpPrompt(P), true)
  assert.equal(isMcpPrompt({ name: 'review', kind: 'prompt', source: 'builtin' }), false)
  assert.deepEqual(mcpInitialValues(P), { texto: '', estilo: '' })
  assert.deepEqual(mcpMissing(P, { texto: '  ' }), ['texto'])
  assert.equal(mcpCanSubmit(T, { texto: 'a' }, false), true)           // de confianza: no hace falta confirmar
  assert.equal(mcpCanSubmit(T, {}, false), false)                      // falta un obligatorio
  assert.equal(mcpCanSubmit(P, { texto: 'a' }, false), false)          // no verificado sin confirmar
  assert.equal(mcpCanSubmit(P, { texto: 'a' }, true), true)
  assert.equal(mcpCanSubmit({ kind: 'prompt', source: 'builtin' }, {}, true), false)
})

test('cuerpo de la petición: solo argumentos con valor; la confirmación solo viaja si hace falta', () => {
  assert.deepEqual(mcpRequestBody(T, { texto: 'a', estilo: ' ' }, true), { server: 'fp', name: 'resumir', arguments: { texto: 'a' } })
  assert.deepEqual(mcpRequestBody(P, { texto: 'a' }, true), { server: 'fp', name: 'resumir', arguments: { texto: 'a' }, acknowledge_untrusted: true })
  assert.equal('acknowledge_untrusted' in mcpRequestBody(P, { texto: 'a' }, false), false)
})

test('borrador: solo texto; sin borrador no se inventa nada', () => {
  assert.equal(mcpDraftText({ draft: { text: 'hola' } }), 'hola')
  assert.equal(mcpDraftText({}), '')
  assert.equal(mcpDraftText({ draft: { text: 5 } }), '')
  assert.equal(mcpDraftText(null), '')
})

test('Chat.jsx vuelca el borrador sin enviar: nunca llama a send() desde el flujo MCP', () => {
  const src = readFileSync(new URL('../src/components/Chat.jsx', import.meta.url), 'utf8')
  const i = src.indexOf('async function insertMcpDraft')
  assert.ok(i > 0)
  const fn = src.slice(i, src.indexOf('\n  }\n', i))
  assert.doesNotMatch(fn, /\bsend\(/)
  assert.match(fn, /\/api\/mcp\/prompts\/get/)
})
