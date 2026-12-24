import test from 'node:test'
import assert from 'node:assert/strict'
import { WIDGETS, TEMPLATES, widgetsFor, thresholdState, formatValue, summarize } from '../src/widgets/registry.js'

test('ids únicos y plantillas solo referencian widgets existentes', () => {
  const ids = WIDGETS.map(w => w.id)
  assert.equal(new Set(ids).size, ids.length)
  for (const [name, list] of Object.entries(TEMPLATES)) for (const id of list) assert.ok(ids.includes(id), `${name}:${id}`)
})
test('cada widget tiene título, métrica y gráfico válido', () => {
  for (const w of WIDGETS) {
    assert.ok(w.title && w.metrics.length, w.id)
    assert.ok(['kpi', 'line', 'stacked'].includes(w.chart), w.id)
  }
})
test('widgetsFor devuelve los de la plantilla y cae a salud', () => {
  assert.deepEqual(widgetsFor('hardware').map(w => w.id), TEMPLATES.hardware)
  assert.deepEqual(widgetsFor('zzz').map(w => w.id), TEMPLATES.salud)
})
test('thresholdState: sin dato no es verde; dirección up y down', () => {
  assert.equal(thresholdState(null, { warn: 1, bad: 2, dir: 'up' }), 'none')
  assert.equal(thresholdState(NaN, null), 'none')
  assert.equal(thresholdState(5, { warn: 75, bad: 92, dir: 'up' }), 'ok')
  assert.equal(thresholdState(80, { warn: 75, bad: 92, dir: 'up' }), 'warn')
  assert.equal(thresholdState(95, { warn: 75, bad: 92, dir: 'up' }), 'bad')
  assert.equal(thresholdState(2, { warn: 8, bad: 3, dir: 'down' }), 'bad')
  assert.equal(thresholdState(20, { warn: 8, bad: 3, dir: 'down' }), 'ok')
})
test('formatValue por unidad', () => {
  assert.equal(formatValue(850, 'ms'), '850 ms')
  assert.equal(formatValue(2500, 'ms'), '2.5 s')
  assert.equal(formatValue(12.34, '%'), '12 %')
  assert.equal(formatValue(1500, 'tokens'), '1.5 k')
  assert.equal(formatValue(undefined, 'ms'), '—')
})
test('summarize: texto accesible y caso vacío', () => {
  assert.match(summarize('Latencia', [{ t: 1, v: 100 }, { t: 2, v: 300 }], 'ms', 'warn'), /último 300 ms.*atención/)
  assert.match(summarize('Latencia', [], 'ms', 'none'), /sin datos/)
})
test('analíticas: ningún texto de los gráficos es una pregunta', async () => {
  for (const l of ['es', 'en', 'de', 'zh', 'fr', 'ca']) {
    const d = (await import(`../src/i18n/${l}.js`)).default
    const q = Object.entries(d).filter(([k, v]) => /^(mx|an)\./.test(k) && /[?？]/.test(v))
    assert.deepEqual(q, [], l)
  }
})
