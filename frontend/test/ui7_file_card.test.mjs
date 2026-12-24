import test from 'node:test'
import assert from 'node:assert/strict'
import { titleOf, coverPlan, kindOf, excerpt, sizeLabel } from '../src/services/fileCard.js'

test('título legible y tipo, como «Informe gamepulse · Documento · PDF»', () => {
  assert.equal(titleOf('informes/informe_gamepulse.pdf'), 'Informe gamepulse')
  assert.equal(kindOf('a.pptx'), 'slides'); assert.equal(kindOf('a.HTML'), 'web'); assert.equal(kindOf('raro.xyz'), 'file')
  assert.equal(sizeLabel(2048), '2 KB')
})

test('portada: documentos por la vista previa SIN scripts, webs e imágenes por raw, texto por sus primeras líneas', () => {
  assert.deepEqual(coverPlan({ path: 'x.pdf' }), { how: 'frame', src: '/api/files/preview?path=x.pdf', portrait: true })
  assert.equal(coverPlan({ path: 'd.pptx', project: 'p1' }).src, '/api/files/preview?path=d.pptx&project=p1')
  assert.equal(coverPlan({ path: 'd.pptx' }).portrait, false)
  assert.equal(coverPlan({ path: 'w/index.html' }).how, 'frame')
  assert.equal(coverPlan({ path: 'f.png' }).how, 'img')
  assert.equal(coverPlan({ path: 'n.md' }).how, 'text')
  assert.equal(excerpt('# Título\n\n**hola**', 'md'), 'Título\n\nhola')
})

test('la portada de una web va en un iframe con sandbox vacío (sin scripts ni navegación)', async () => {
  const { readFileSync } = await import('node:fs')
  const src = readFileSync(new URL('../src/components/FileCard.jsx', import.meta.url), 'utf8')
  assert.match(src, /<iframe [^>]*sandbox=""/)
})
