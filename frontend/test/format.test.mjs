import { test } from 'node:test'
import assert from 'node:assert/strict'
import { fmtBytes, restoreSummary } from '../src/services/format.js'

test('fmtBytes', () => {
  assert.equal(fmtBytes(512), '512 B')
  assert.equal(fmtBytes(1536), '1.5 KB')
  assert.equal(fmtBytes(50 * 1024 * 1024), '50 MB')
  assert.equal(fmtBytes(undefined), '')
})
test('restoreSummary usa nuevas/total y tolera informes incompletos', () => {
  assert.deepEqual(restoreSummary({ ok: true, conversations: { total: 5, nuevas: 2 }, memories: { total: 9, nuevas: 0 } }),
    [{ k: 'conversations', n: 2, of: 5 }, { k: 'memories', n: 0, of: 9 }, { k: 'files', n: 0, of: 0 }])
  assert.deepEqual(restoreSummary({ ok: false }), [])
})
