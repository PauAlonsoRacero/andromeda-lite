import { test } from 'node:test'
import assert from 'node:assert/strict'
import { systemCards, formatSys, fmtBytes, loadedSummary, SYS_THRESHOLDS } from '../src/widgets/system.js'
import { thresholdState } from '../src/widgets/registry.js'

const GB = 1024 ** 3
const d = { ram: { total: 16 * GB, available: 4 * GB, used_pct: 75 }, swap: { total: 0, used_pct: null },
  disk: { total: 500 * GB, free: 20 * GB, used_pct: 96, free_pct: 4 }, process_rss: 300 * 1024 ** 2,
  data: { bytes: 5e6, files: 12, partial: false }, models: { bytes: 40 * GB, files: 90, partial: true }, facts: 7 }

test('tarjetas y estados', () => {
  const c = Object.fromEntries(systemCards(d).map(x => [x.id, x]))
  assert.equal(c.ram.value, 75); assert.equal(thresholdState(c.ram.value, c.ram.th), 'ok')
  assert.equal(thresholdState(c.disk.value, c.disk.th), 'bad')            // 4 % libre
  assert.equal(c.swap.value, null); assert.equal(c.swap.sub, 'sin swap')
  assert.equal(c.models.sub, '≥ 90 archivos'); assert.equal(c.facts.value, 7)
})

test('sin datos no se pinta como 0 ni como normal', () => {
  const c = Object.fromEntries(systemCards({ ram: null, disk: null, swap: null, data: null, models: null }).map(x => [x.id, x]))
  assert.equal(formatSys(c.ram.value, '%'), '—')
  assert.equal(thresholdState(c.ram.value, c.ram.th), 'none'); assert.equal(thresholdState(c.disk.value, c.disk.th), 'none')
  assert.deepEqual(systemCards(null), [])
})

test('formato', () => {
  assert.equal(fmtBytes(40 * GB), '40 GB'); assert.equal(fmtBytes(1.5 * GB), '1.5 GB'); assert.equal(fmtBytes(5 * 1024 ** 2), '5 MB'); assert.equal(fmtBytes(null), '—')
  assert.equal(formatSys(7.25, '%'), '7.3 %'); assert.equal(formatSys(80, '%'), '80 %')
  assert.deepEqual(SYS_THRESHOLDS.disk, { warn: 15, bad: 5, dir: 'down' })
})

test('modelos cargados', () => {
  assert.deepEqual(loadedSummary([{ model: 'a', size: 10, size_vram: 5 }, { model: 'b', size: 0 }]), [{ model: 'a', size: 10, gpuPct: 50 }, { model: 'b', size: 0, gpuPct: null }])
  assert.equal(loadedSummary(null), null); assert.deepEqual(loadedSummary([]), [])
})

import { splitLoaded } from '../src/widgets/system.js'
test('splitLoaded separa LLM y embeddings y avisa de más de un LLM', () => {
  const r = splitLoaded([{ model: 'llama3.1:8b', size: 10 }, { model: 'gemma3:12b', size: 20 }, { model: 'nomic-embed-text:latest', size: 1 }])
  assert.equal(r.llms.length, 2); assert.equal(r.embeddings.length, 1); assert.equal(r.multi, true)
  assert.equal(splitLoaded([{ model: 'qwen3:8b', size: 1 }]).multi, false)
  assert.equal(splitLoaded(null), null)
})
