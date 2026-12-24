import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const src = readFileSync(new URL('../src/components/ProjectsPanel.jsx', import.meta.url), 'utf8')

test('columna lateral ocultable desde el menú y con atajo', () => {
  assert.match(src, /inspector\(\) \? 'pj\.hide_inspector' : 'pj\.show_inspector'/)   // entrada del menú «···»
  assert.match(src, /hidden=\{!inspector\(\)\}/)
  assert.match(src, /id="pj-inspector"/)
  assert.match(src, /e\.altKey && \(e\.key === 'i'/)
})

test('estados de carga, vacío y error en los archivos', () => {
  assert.match(src, /t\('pj\.loading'\)/)
  assert.match(src, /t\('proj\.no_files'\)/)
  assert.match(src, /t\('pj\.files_error'\)/)
})

test('los nombres de archivo son accesibles por teclado', () => {
  const i = src.indexOf('class="pj-file-n"')
  assert.ok(i > 0 && src.slice(i, i + 300).includes('onKeyDown'))
})

test('sin controles nativos falsos ni dependencia de la nube', () => {
  assert.doesNotMatch(src, /traffic-light|semaforo|https?:\/\/(?!127\.0\.0\.1)/)
})
