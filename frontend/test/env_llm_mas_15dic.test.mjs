import test from 'node:test'
import assert from 'node:assert/strict'
import { runUtility, askData, askWidget, fillRange, fillColumn, CUSTOM_MAX, FILL_MAX_ROWS } from '../src/artifacts/shared/envutils.js'
import es from '../src/i18n/art2/es.js'
import en from '../src/i18n/art2/en.js'
import de from '../src/i18n/art2/de.js'
import zh from '../src/i18n/art2/zh.js'
import fr from '../src/i18n/art2/fr.js'
import ca from '../src/i18n/art2/ca.js'

const espia = (resp = {}) => {
  const calls = []
  const f = async (u, o) => { calls.push([u, JSON.parse(o.body)]); return { ok: true, json: async () => resp } }
  return [calls, f]
}

test('la utilidad propia manda la instrucción recortada; las demás no', async () => {
  const [calls, f] = espia({ text: 'ok' })
  await runUtility('a1', 'custom', { instruction: '  x'.padEnd(CUSTOM_MAX + 50, 'y') }, f)
  await runUtility('a1', 'summary', { instruction: 'no' }, f)
  assert.equal(calls[0][1].instruction.length, CUSTOM_MAX)
  assert.equal('instruction' in calls[1][1], false)
})

test('preguntar a los datos va a su ruta y la respuesta se convierte en widget', async () => {
  const [calls, f] = espia({ sql: 'SELECT 1' })
  await askData('a b', ' ¿total? ', {}, f)
  assert.equal(calls[0][0], '/api/art2/a%20b/data/ask')
  assert.equal(calls[0][1].question, '¿total?')
  assert.deepEqual(askWidget([{ id: 'w1' }], { question: 'total', sql: 'SELECT SUM(x) FROM data', columns: ['s'], rows: [[3]] }),
    { id: 'w2', kind: 'stat', title: 'total', sql: 'SELECT SUM(x) FROM data' })
  assert.equal(askWidget([], { sql: 'SELECT * FROM data', columns: ['a', 'b'], rows: [[1, 2]] }).kind, 'table')
})

test('el rango de relleno salta la cabecera, para en la última fila con datos y se limita a 50', async () => {
  const sheet = { header_rows: 1, rows: [['Prod', 'Cat'], ['a', ''], ['b', ''], ['', ''], ['', 'x']] }
  assert.deepEqual(fillRange(sheet, [0, 1]), { column: 1, from_row: 1, to_row: 2, header_rows: 1 })
  const grande = { header_rows: 0, rows: Array.from({ length: 120 }, () => ['v', '']) }
  const r = fillRange(grande, [10, 1])
  assert.equal(r.to_row - r.from_row + 1, FILL_MAX_ROWS)
  const [calls, f] = espia({ ops: [] })
  await fillColumn('a1', { ...r, instruction: ' x ' }, f)
  assert.equal(calls[0][0], '/api/art2/a1/sheet/fill')
  assert.equal(calls[0][1].instruction, 'x')
})

test('textos nuevos en los 6 idiomas', () => {
  const claves = ['art2.util_custom', 'art2.util_custom_ph', 'art2.util_custom_run', 'data.ask', 'data.ask_ph', 'data.ask_d', 'data.ask_go', 'data.ask_add',
    'sheet.fill', 'sheet.fill_ph', 'sheet.fill_d', 'sheet.fill_go', 'sheet.fill_apply', 'sheet.fill_none']
  for (const d of [es, en, de, zh, fr, ca]) for (const k of claves) assert.ok(d[k], k)
  for (const d of [es, en, de, zh, fr, ca]) { assert.match(d['sheet.fill'], /\{col\}/); assert.match(d['sheet.fill_apply'], /\{n\}/) }
})
