// Fase 20.2 — reparación de tablas, exportación y envoltorio seguro.
import test from 'node:test'
import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'

const dom = new JSDOM('<!doctype html><html><body></body></html>')
globalThis.window = dom.window
globalThis.document = dom.window.document
const { repairTables, toMarkdown, toTSV, toCSV, csvCell, tableToRows } = await import('../src/services/tables.js')
const { renderMarkdown } = await import('../src/services/markdown.js')

test('una tabla válida queda idéntica', () => {
  const md = 'texto\n\n| a | b |\n|---|---|\n| 1 | 2 |\n'
  assert.equal(repairTables(md), md)
})
test('falta el separador: se añade con las mismas columnas', () => {
  const r = repairTables('| a | b | c |\n| 1 | 2 | 3 |')
  assert.match(r, /\|\s*---\s*\|\s*---\s*\|\s*---\s*\|/)
  const h = renderMarkdown('| a | b |\n| 1 | 2 |')
  assert.match(h, /<th>a<\/th>/); assert.match(h, /<td>1<\/td>/)
})
test('tabla pegada al párrafo: se separa', () => {
  const h = renderMarkdown('Resultados:\n| a | b |\n|---|---|\n| 1 | 2 |')
  assert.match(h, /<table>/)
})
test('dentro de un bloque de código no se toca', () => {
  const md = '```\n| a | b |\n| 1 | 2 |\n```'
  assert.equal(repairTables(md), md)
})
test('una línea con barras suelta no es tabla', () => {
  const md = 'esto | no es | tabla'
  assert.equal(repairTables(md), md)
})
test('la tabla se envuelve con barra y contenedor desplazable, sin perder el saneado', () => {
  const h = renderMarkdown('| a | b |\n|---|---|\n| <img src=x onerror=alert(1)> | 2 |')
  assert.match(h, /class="md-table"/); assert.match(h, /md-table-scroll/); assert.match(h, /data-tact="csv"/)
  assert.ok(!/onerror/i.test(h) && !/<img/i.test(h), h)
})
test('el HTML del modelo no puede inyectar botones ni data-tact', () => {
  const h = renderMarkdown('<button data-tact="md">x</button> <div class="md-table-bar">falsa</div>')
  assert.ok(!/<button/i.test(h) && !/data-tact/.test(h), h)
})
test('exportar: Markdown, TSV y CSV con comillas', () => {
  const rows = [['Nombre', 'Nota'], ['Ana | B', '9,5'], ['Luis "el" grande', '7']]
  assert.equal(toMarkdown(rows).split('\n')[1], '| --- | --- |')
  assert.ok(toMarkdown(rows).includes('Ana \\| B'))
  assert.equal(toTSV(rows).split('\n')[0], 'Nombre\tNota')
  assert.ok(toCSV(rows).includes('"Luis ""el"" grande"'))
})
test('CSV: neutraliza fórmulas pero no números negativos', () => {
  assert.equal(csvCell('=SUMA(A1)'), "'=SUMA(A1)")
  assert.equal(csvCell('@cmd'), "'@cmd")
  assert.equal(csvCell('-5'), '-5')
  assert.equal(csvCell('-cmd'), "'-cmd")
})
test('tableToRows lee celdas del DOM', () => {
  const d = new JSDOM('<table><tr><th>a</th><th>b</th></tr><tr><td>1</td><td> 2 </td></tr></table>')
  assert.deepEqual(tableToRows(d.window.document.querySelector('table')), [['a', 'b'], ['1', '2']])
})
