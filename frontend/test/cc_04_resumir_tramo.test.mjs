import test from 'node:test'
import assert from 'node:assert/strict'
import { summaryRequestBody, applyPartialSummary, summaryMarkerInfo } from '../src/services/rewind.js'

const MS = Array.from({ length: 8 }, (_, i) => ({ id: 'm' + i, role: i % 2 ? 'assistant' : 'user', content: 'c' + i }))
test('summaryRequestBody: solo role/content, sin mensajes a medias, foco acotado', () => {
  const b = summaryRequestBody({ messages: [...MS, { id: 'x', role: 'assistant', content: 'a', streaming: true }], mode: 'from', index: 3, focus: 'x'.repeat(500), convId: 'c1' })
  assert.equal(b.messages.length, 8); assert.deepEqual(Object.keys(b.messages[0]), ['role', 'content']); assert.equal(b.focus.length, 300)
})
test('applyPartialSummary: prefijo y sufijo literales, marcador y reglas', () => {
  const resp = { range: [3, 7], marker: { role: 'system', content: 'R' }, rules_message: { role: 'system', content: 'reglas' }, archive_id: 'ab1', freed_tokens: 900 }
  const out = applyPartialSummary(MS, resp)
  assert.deepEqual(out.slice(0, 3), MS.slice(0, 3)); assert.ok(out[0] === MS[0])
  assert.equal(out[3].partial_summary, true); assert.equal(out[4].content, 'reglas'); assert.equal(out.length, 5)
  assert.deepEqual(summaryMarkerInfo(resp), { from: 4, to: 8, freed: 900, archiveId: 'ab1' })
  assert.equal(applyPartialSummary(MS, { range: [3, 99], marker: {} }), null); assert.equal(applyPartialSummary(MS, null), null)
})
