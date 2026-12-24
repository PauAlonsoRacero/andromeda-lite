import test from 'node:test'
import assert from 'node:assert/strict'
import { splitStable, makeIncremental, escapeHtml } from '../src/services/incremental.js'
import { applyEvents, emptyRun } from '../src/services/agentRun.js'

test('la parte estable llega hasta el último párrafo cerrado', () => {
  const r = splitStable('Uno\n\nDos\n\nTres a medi')
  assert.equal(r.stable, 'Uno\n\nDos\n\n'); assert.equal(r.tail, 'Tres a medi')
})
test('un bloque de código sin cerrar no se parte aunque tenga líneas en blanco', () => {
  const r = splitStable('Hola\n\n```py\na = 1\n\nb = 2')
  assert.equal(r.stable, 'Hola\n\n'); assert.ok(r.tail.startsWith('```py'))
  const c = splitStable('```py\na\n\nb\n```\n\nfin')
  assert.equal(c.tail, 'fin'); assert.ok(c.stable.endsWith('```\n\n'))
})
test('sin saltos todo es cola; vacío no falla', () => {
  assert.deepEqual(splitStable('hola'), { stable: '', tail: 'hola' })
  assert.deepEqual(splitStable(''), { stable: '', tail: '' })
  assert.deepEqual(splitStable(null), { stable: '', tail: '' })
})
test('solo se re-renderiza la parte estable cuando crece', () => {
  let n = 0; const inc = makeIncremental((x) => { n++; return `<p>${x.length}</p>` })
  inc('a'); inc('ab'); inc('abc')
  assert.equal(n, 0)
  inc('abc\n\nd'); inc('abc\n\nde'); inc('abc\n\ndef')
  assert.equal(n, 1)
  inc('abc\n\ndef\n\ng')
  assert.equal(n, 2)
})
test('la cola se escapa (sin HTML ni XSS)', () => {
  const o = makeIncremental((x) => x)('<img src=x onerror=alert(1)>\nlinea')
  assert.ok(!o.tailHtml.includes('<img')); assert.ok(o.tailHtml.includes('&lt;img')); assert.ok(o.tailHtml.includes('<br>'))
  assert.equal(escapeHtml('&<>'), '&amp;&lt;&gt;')
})
test('assistant_delta acumula y se descarta con la respuesta final o una herramienta', () => {
  let r = applyEvents(emptyRun(), [{ type: 'assistant_delta', text: 'Ho' }, { type: 'assistant_delta', text: 'la' }], 2)
  assert.equal(r.live, 'Hola')
  assert.equal(applyEvents(r, [{ type: 'tool', name: 'list_dir', args: {} }]).live, '')
  assert.equal(applyEvents(r, [{ type: 'assistant', text: 'Hola' }]).live, '')
  assert.equal(r.steps.length, 0)
})

// PERF-ARCH 2: las partes sin cambios conservan su identidad entre fotogramas (`<Index>` + memo no las reconstruye)
import { reuseParts } from '../src/services/incremental.js'
test('reuseParts: conserva la referencia de lo igual y reemplaza solo lo que cambió', () => {
  const a = [{ type: 'text', content: 'uno' }, { type: 'code', lang: 'py', content: 'x=1' }, { type: 'text', content: 'dos' }]
  const b = [{ type: 'text', content: 'uno' }, { type: 'code', lang: 'py', content: 'x=1' }, { type: 'text', content: 'dos y más' }]
  const r = reuseParts(a, b)
  assert.equal(r[0], a[0]); assert.equal(r[1], a[1]); assert.equal(r[2], b[2])
  assert.deepEqual(r, b)
})
test('reuseParts: tipo o lenguaje distinto no se reutiliza; sin previo devuelve lo nuevo', () => {
  const a = [{ type: 'text', content: 'x' }]
  const b = [{ type: 'code', lang: '', content: 'x' }]
  assert.equal(reuseParts(a, b)[0], b[0])
  assert.equal(reuseParts([], b), b)
  assert.equal(reuseParts(null, b), b)
  assert.deepEqual(reuseParts(a, []), [])
})
