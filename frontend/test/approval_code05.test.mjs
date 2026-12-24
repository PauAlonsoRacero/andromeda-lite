import test from 'node:test'
import assert from 'node:assert/strict'
import { cardRows, shortFp, approvalBody, canSession, riskKey } from '../src/services/approvalcard.js'

const FILE = { tool: 'write_file', kind: 'file', risk: 'destructive', destination: { kind: 'file', value: 'src/a.py', inside_workspace: true },
  args: { path: 'src/a.py', content: 'x' }, diff: '--- antes\n+++ después\n-a\n+b\n', fingerprint: 'abcdef0123456789' }

test('cardRows: destino y argumentos completos, nunca recortados', () => {
  const big = 'x'.repeat(10000)
  const rows = cardRows({ ...FILE, diff: '', args: { path: 'a', content: big } })
  assert.equal(rows.find(r => r.id === 'dest').value, 'src/a.py')
  assert.equal(rows.find(r => r.id === 'arg:content').value.length, 10000)
})
test('cardRows: con diff, el contenido se ve en él y no se repite', () => {
  assert.deepEqual(cardRows({ ...FILE, args: { ...FILE.args, nuevo: true } }).map(r => r.id), ['dest', 'arg:nuevo'])
})
test('cardRows: comando literal (una sola vez) y origen en mover', () => {
  const c = cardRows({ tool: 'run_command', kind: 'command', command: 'ls -la', destination: { kind: 'command', value: 'ls -la' }, args: { command: 'ls -la' } })
  assert.deepEqual(c.map(r => [r.label, r.value]), [['ag.card_command', 'ls -la']])
  const m = cardRows({ tool: 'move', kind: 'file', destination: { kind: 'file', value: 'b', source: 'a', inside_workspace: true }, args: { src: 'a', dst: 'b' } })
  assert.equal(m.find(r => r.id === 'source').value, 'a')
})
test('cardRows: aviso si el destino está fuera del proyecto', () => {
  const r = cardRows({ ...FILE, destination: { ...FILE.destination, inside_workspace: false } })
  assert.equal(r.find(x => x.id === 'dest').warn, true)
})
test('shortFp y riskKey', () => {
  assert.equal(shortFp('abcdef0123456789'), 'abcdef01')
  assert.equal(riskKey('execute'), 'ag.risk_execute')
  assert.equal(riskKey('rara'), 'ag.risk_modify')
})
test('approvalBody: una vez, sesión, denegar y denegar explicando', () => {
  assert.deepEqual(approvalBody('r1', 'once'), { id: 'r1', allow: true, scope: 'once' })
  assert.deepEqual(approvalBody('r1', 'session'), { id: 'r1', allow: true, scope: 'session' })
  assert.deepEqual(approvalBody('r1', 'deny'), { id: 'r1', allow: false })
  assert.deepEqual(approvalBody('r1', 'deny', '  usa b.txt  '), { id: 'r1', allow: false, note: 'usa b.txt' })
  assert.deepEqual(approvalBody('r1', 'raro'), { id: 'r1', allow: false })        // lo desconocido nunca aprueba
})
test('canSession: no se ofrece fuera del proyecto ni sin tarjeta', () => {
  assert.equal(canSession(FILE), true)
  assert.equal(canSession({ ...FILE, destination: { ...FILE.destination, inside_workspace: false } }), false)
  assert.equal(canSession(null), false)
})
