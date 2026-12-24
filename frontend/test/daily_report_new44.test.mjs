import { test } from 'node:test'
import assert from 'node:assert/strict'
import { parseSources, formatSources } from '../src/services/dailyReport.js'

test('NEW-44: fuentes ida y vuelta', () => {
  const txt = 'rss https://a.ejemplo.com/feed Blog A\nfolder /home/x/notas Notas\n\nweb nada'
  const s = parseSources(txt)
  assert.deepEqual(s, [{ kind: 'rss', url: 'https://a.ejemplo.com/feed', name: 'Blog A' }, { kind: 'folder', path: '/home/x/notas', name: 'Notas' }])
  assert.equal(formatSources(s), 'rss https://a.ejemplo.com/feed Blog A\nfolder /home/x/notas Notas')
})
