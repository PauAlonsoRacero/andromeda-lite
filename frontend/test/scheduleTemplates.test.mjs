import test from 'node:test'
import assert from 'node:assert/strict'
import { SCHEDULE_TEMPLATES, applyTemplate } from '../src/widgets/scheduleTemplates.js'

test('ninguna plantilla pide escritura ni trae ventana horaria', () => {
  for (const x of SCHEDULE_TEMPLATES) {
    assert.notEqual(x.tools, 'act')
    assert.ok(['daily', 'weekly', 'interval', 'once'].includes(x.kind))
  }
})
test('applyTemplate rellena título y prompt con la traducción y conserva el resto', () => {
  const tr = (k) => '«' + k + '»'
  const base = { title: 'x', prompt: 'y', kind: 'once', tools: 'act', wfrom: '09:00', wto: '10:00', when: 'z' }
  const r = applyTemplate('watch', base, tr)
  assert.equal(r.title, '«sch.tpl.watch.name»')
  assert.equal(r.prompt, '«sch.tpl.watch.prompt»')
  assert.equal(r.kind, 'interval'); assert.equal(r.tools, 'read'); assert.equal(r.every_min, 360)
  assert.equal(r.wfrom, ''); assert.equal(r.when, 'z')
  assert.equal(applyTemplate('nope', base, tr), null)
})
