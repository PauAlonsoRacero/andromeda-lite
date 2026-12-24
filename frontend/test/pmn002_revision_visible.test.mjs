// PMN-002 — la revisión diferida visible: estados del backend y «Revisar ahora» cubiertos por textos y llamadas reales.
import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { i18nText } from './_i18n_text.mjs'

const jsx = fs.readFileSync(new URL('../src/components/MemoryExtras.jsx', import.meta.url), 'utf8')
const txt = i18nText()
const ESTADOS = ['ready', 'paused', 'waiting_idle', 'waiting_window', 'unchanged', 'backoff', 'running', 'unavailable']   // consolidation_job.describe
const RUN = ['done', 'unchanged', 'busy', 'cooldown', 'cancelled', 'failed', 'unavailable']                             // consolidation_job.run_now

test('cada estado y cada resultado de «Revisar ahora» tiene texto en los seis idiomas', () => {
  for (const e of ESTADOS) assert.equal((txt.match(new RegExp(`'p5\\.st_${e}':`, 'g')) || []).length, 6, e)
  for (const r of RUN) assert.equal((txt.match(new RegExp(`'p5\\.run_${r}':`, 'g')) || []).length, 6, r)
})

test('la interfaz usa las rutas reales, separa reglas de propuestas y permite cancelar y modo sin modelo', () => {
  for (const r of ['/api/memory-review/run', '/api/memory-review/run/cancel']) assert.ok(jsx.includes(r), r)
  for (const k of ['p5.rules_label', 'p5.model_label', 'p5.run_now', 'p5.cancel', 'p5.run_rules', 'p5.next_at']) assert.ok(jsx.includes(k), k)
  assert.ok(jsx.includes('use_model'))
  for (const e of ESTADOS) assert.ok(jsx.includes(`'${e}'`), e)
})
