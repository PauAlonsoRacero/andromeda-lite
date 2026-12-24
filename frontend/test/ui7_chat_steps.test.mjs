import test from 'node:test'
import assert from 'node:assert/strict'
import { pushStep, closeSteps, totalMs, worthSummary, summaryText, fmtSecs, domainOf } from '../src/services/chatSteps.js'

const T = { 'ui7.st_searched': 'buscó en internet', 'ui7.st_read_n': 'leyó {n} fuentes', 'ui7.st_read_one': 'leyó 1 fuente', 'ui7.st_thought': 'pensó la respuesta', 'ui7.st_memory': 'usó tu memoria', 'ui7.st_docs_n': '{n} documentos', 'ui7.st_docs_one': '1 documento' }
const t = (k) => T[k] || k

test('cada fase real abre un paso y cierra el anterior; repetir fase solo cambia la etiqueta', () => {
  let s = pushStep([], { phase: 'queued', label: 'En cola' }, 0)
  s = pushStep(s, { phase: 'thinking', label: 'Pensando' }, 100)
  assert.equal(s.length, 1); assert.equal(s[0].phase, 'thinking')
  s = pushStep(s, { phase: 'searching', label: 'Buscando' }, 500)
  s = pushStep(s, { phase: 'searching', label: 'Buscando «x»' }, 600)
  s = pushStep(s, { phase: 'writing', label: 'Escribiendo' }, 2500)
  assert.deepEqual(s.map(x => x.phase), ['thinking', 'searching', 'writing'])
  assert.equal(s[1].label, 'Buscando «x»'); assert.equal(s[1].t1, 2500)
  s = closeSteps(s, 4000)
  assert.equal(totalMs(s), 4000); assert.equal(fmtSecs(4000), '4 s'); assert.equal(fmtSecs(65000), '1 min 5 s')
})

test('resumen plegable solo cuando hubo búsqueda o fuentes, con el texto tipo Claude', () => {
  const plain = [{ phase: 'thinking' }, { phase: 'writing' }]
  assert.equal(worthSummary(plain, {}), false)
  const web = [{ phase: 'thinking' }, { phase: 'searching' }, { phase: 'writing' }]
  assert.equal(worthSummary(web, {}), true)
  assert.equal(summaryText(web, { web_sources: [{ url: 'https://www.a.com/x' }, { url: 'https://b.org' }] }, t), 'Buscó en internet, leyó 2 fuentes')
  assert.equal(domainOf('https://www.a.com/x'), 'a.com')
})
