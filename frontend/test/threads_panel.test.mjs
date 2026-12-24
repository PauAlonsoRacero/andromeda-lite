import test from 'node:test'
import assert from 'node:assert/strict'
import { threadGroups } from '../src/services/threads.js'

test('Los hilos se filtran por sesión, texto y estado efectivo', () => {
  const wait = { parent:'A', state:'blocked', preview:'Decisión' }
  const done = { ...wait, resolved:true }
  const work = { parent:'B', state:'working' }
  const rows = [wait, done, work]
  assert.deepEqual(threadGroups(rows, 'decision','A'), {waiting:[wait], active:[], finished:[], resolved:[done]})
  assert.deepEqual(threadGroups(rows,'','B').active,[work])
  assert.deepEqual(threadGroups(rows,'','B').waiting,[])
})
