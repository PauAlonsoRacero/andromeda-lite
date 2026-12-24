// ART2-012 / ART2-018: lógica pura de la rejilla de la Hoja (navegación por teclado, virtualización, operaciones) y del arranque desde archivo.
import test from 'node:test'
import assert from 'node:assert/strict'
import { performance } from 'node:perf_hooks'
import {
  ROW_H, MAX_ROWS, MAX_COLS, parseRef, isV2, sheetsOf, activeIndex, quoteSheet, nextSheetName, opCelda, rawOf, mostrar, cfStyle, visibleWindow, scrollToRow,
  nextCell, afterCommit, editStart, ariaGrid, gridCost, valuesUrl, valuesAction, colType,
} from '../src/artifacts/sheet/sheetgrid.js'
import { classifyStartFile, importBody, importSummary, importFile, toBase64, IMPORT_MAX, startFileText } from '../src/services/artifactshell.js'

test('v1 es un libro de una pestaña «Hoja1»; v2 usa sus pestañas y «active»', () => {
  const v1 = { columns: 3, rows: [['a']] }
  assert.deepEqual(sheetsOf(v1).map((s) => s.name), ['Hoja1']); assert.equal(isV2(v1), false)
  const v2 = { version: 2, sheets: [{ name: 'A', columns: 1, rows: [[1]] }, { name: 'B', columns: 1, rows: [[2]] }], active: 1 }
  assert.equal(isV2(v2), true); assert.equal(activeIndex(v2), 1); assert.equal(activeIndex({ ...v2, active: 9 }), 0)
  assert.equal(nextSheetName(v2), 'Hoja3'); assert.equal(nextSheetName(v1), 'Hoja2')
})

test('referencias con pestaña: se entrecomilla lo que no es un identificador simple', () => {
  assert.equal(quoteSheet('Gastos'), 'Gastos'); assert.equal(quoteSheet('Mi hoja'), "'Mi hoja'"); assert.equal(quoteSheet("O'Neil"), "'O''Neil'"); assert.equal(quoteSheet('Q1'), "'Q1'")
  assert.deepEqual(opCelda(1, 2, '7', { sheet: 'Mi hoja', v2: true }), { op: 'cell_set', ref: "'Mi hoja'!C2", value: 7 })
  assert.deepEqual(opCelda(0, 0, 'x', { sheet: 'Hoja1', v2: false }), { op: 'cell_set', ref: 'A1', value: 'x' })
  assert.deepEqual(opCelda(0, 0, 'sí', { colType: 'checkbox' }), { op: 'cell_set', ref: 'A1', value: true })
  assert.deepEqual(opCelda(0, 0, '=A2*2'), { op: 'cell_set', ref: 'A1', value: '=A2*2' })
  assert.deepEqual(parseRef('b12'), [11, 1]); assert.equal(parseRef('AA1'), null)
})

test('navegación 500×26 solo con teclado: cada tecla del patrón ARIA grid', () => {
  const o = { rows: MAX_ROWS, cols: MAX_COLS, page: 10 }
  assert.deepEqual(nextCell([0, 0], 'ArrowUp', o), [0, 0]); assert.deepEqual(nextCell([0, 0], 'ArrowLeft', o), [0, 0])
  assert.deepEqual(nextCell([499, 25], 'ArrowDown', o), [499, 25]); assert.deepEqual(nextCell([499, 25], 'ArrowRight', o), [499, 25])
  assert.deepEqual(nextCell([5, 5], 'Home', o), [5, 0]); assert.deepEqual(nextCell([5, 5], 'End', o), [5, 25])
  assert.deepEqual(nextCell([5, 5], 'Home', { ...o, ctrl: true }), [0, 0]); assert.deepEqual(nextCell([5, 5], 'End', { ...o, ctrl: true }), [499, 25])
  assert.deepEqual(nextCell([5, 5], 'PageDown', o), [15, 5]); assert.deepEqual(nextCell([5, 5], 'PageUp', o), [0, 5])
  assert.deepEqual(nextCell([5, 5], 'ArrowDown', { ...o, ctrl: true }), [499, 5])
  assert.equal(nextCell([0, 0], 'a', o), null)
  // recorrer TODA la hoja con solo flechas: 500×26 = 13 000 celdas, todas alcanzables y sin salirse
  let sel = [0, 0]; const vistas = new Set()
  for (let r = 0; r < MAX_ROWS; r++) { for (let c = 0; c < MAX_COLS; c++) { vistas.add(sel.join(',')); if (c < MAX_COLS - 1) sel = nextCell(sel, 'ArrowRight', o) } ; if (r < MAX_ROWS - 1) { sel = nextCell(sel, 'ArrowDown', o); sel = nextCell(sel, 'Home', o) } }
  assert.equal(vistas.size, 13000)
})

test('confirmar edición: Enter baja, Mayús+Enter sube, Tab avanza y salta de fila', () => {
  const o = { rows: 500, cols: 26 }
  assert.deepEqual(afterCommit([3, 4], 'enter', o), [4, 4]); assert.deepEqual(afterCommit([3, 4], 'shift-enter', o), [2, 4])
  assert.deepEqual(afterCommit([3, 25], 'tab', o), [4, 0]); assert.deepEqual(afterCommit([3, 0], 'shift-tab', o), [2, 25]); assert.deepEqual(afterCommit([499, 25], 'tab', o), [499, 0])
})

test('empezar a editar: F2/Enter con contenido, un carácter lo sustituye, Supr borra, Ctrl+tecla no edita', () => {
  assert.deepEqual(editStart({ key: 'F2' }), { replace: false }); assert.deepEqual(editStart({ key: 'Enter' }), { replace: false })
  assert.deepEqual(editStart({ key: '=' }), { replace: true, text: '=' }); assert.deepEqual(editStart({ key: 'Delete' }), { clear: true })
  assert.equal(editStart({ key: 'c', ctrlKey: true }), null); assert.equal(editStart({ key: 'Shift' }), null); assert.equal(editStart({ key: ' ' }), null)
})

test('virtualización: solo la ventana visible + margen; el relleno suma la altura total', () => {
  const w = visibleWindow({ scrollTop: 0, viewportH: 420, total: 500 })
  assert.equal(w.start, 0); assert.equal(w.end, Math.ceil(420 / ROW_H) + 6); assert.equal(w.padTop, 0)
  assert.equal(w.padTop + (w.end - w.start) * ROW_H + w.padBottom, 500 * ROW_H)
  const m = visibleWindow({ scrollTop: 7000, viewportH: 420, total: 500 })
  assert.equal(m.padTop + (m.end - m.start) * ROW_H + m.padBottom, 500 * ROW_H); assert.ok(m.start > 200 && m.end - m.start < 40)
  const f = visibleWindow({ scrollTop: 999999, viewportH: 420, total: 500 })
  assert.equal(f.end, 500); assert.equal(f.padBottom, 0)
  assert.equal(scrollToRow(0, { scrollTop: 100, viewportH: 400 }), 0); assert.equal(scrollToRow(30, { scrollTop: 0, viewportH: 400 }), 30 * ROW_H + ROW_H - 400)
  assert.equal(scrollToRow(5, { scrollTop: 0, viewportH: 400 }), 0)
})

test('ARIA: una parada de tabulación y cuentas con cabeceras (G-11: 500×26)', () => {
  const a = ariaGrid(500, 26)
  assert.equal(a.role, 'grid'); assert.equal(a['aria-rowcount'], 501); assert.equal(a['aria-colcount'], 27)
  const c = gridCost(500, 26, visibleWindow({ scrollTop: 0, viewportH: 420, total: 500 }))
  assert.equal(c.tabStopsBefore, 13000); assert.equal(c.tabStopsNow, 1)
  assert.ok(c.cellNodesNow <= 26 * 25 && c.cellNodesNow < c.cellNodesBefore / 15)
  console.log(`ART2-012 medido (N=500×26, ventana de 420 px, fila ${ROW_H} px, margen 6): paradas de tabulación ${c.tabStopsBefore} → ${c.tabStopsNow}; celdas en el DOM ${c.cellNodesBefore} → ${c.cellNodesNow}`)
})

test('rendimiento de la lógica de la rejilla: 13 000 pulsaciones de flecha y 2 000 ventanas', () => {
  const o = { rows: 500, cols: 26, page: 10 }
  const t0 = performance.now(); let sel = [0, 0]
  for (let i = 0; i < 13000; i++) sel = nextCell(sel, i % 26 === 25 ? 'ArrowDown' : 'ArrowRight', o) || sel
  for (let i = 0; i < 2000; i++) visibleWindow({ scrollTop: i * 7, viewportH: 420, total: 500 })
  const ms = performance.now() - t0
  console.log(`ART2-012 lógica pura: 13 000 teclas + 2 000 ventanas = ${ms.toFixed(2)} ms (node ${process.version}); el pintado real en WKWebView/WebView2 queda BLOQUEADO`)
  assert.ok(ms < 500)
})

test('formato condicional: solo colores #rrggbb (el contenido es no confiable) y valores', () => {
  const f = { B2: { bg: '#f8d7da', color: '#842029', bold: true }, B3: { bg: 'url(javascript:x)', color: 'red' }, C1: { bg: '#00ff00' } }
  assert.equal(cfStyle(f, 'B2'), 'background:#f8d7da;color:#842029;font-weight:600'); assert.equal(cfStyle(f, 'B3'), ''); assert.equal(cfStyle(f, 'Z9'), ''); assert.equal(cfStyle(null, 'A1'), '')
  assert.equal(mostrar([[true, false, 3.5, '#REF!']], 0, 0), '✓'); assert.equal(mostrar([[true, false]], 0, 1), ''); assert.equal(mostrar([[1, 2, 3.5]], 0, 2), '3.5')
  assert.equal(rawOf({ rows: [['=A1+1', 3]] }, 0, 0), '=A1+1'); assert.equal(rawOf({ rows: [] }, 4, 4), ''); assert.equal(colType({ cols: [{ type: 'date' }] }, 0), 'date'); assert.equal(colType({}, 3), 'auto')
})

test('valores: URL con revisión y acción según el estado HTTP', () => {
  assert.equal(valuesUrl('ab12', 7), '/api/art/ab12/values?rev=7'); assert.equal(valuesAction(200), 'use'); assert.equal(valuesAction(409), 'stale'); assert.equal(valuesAction(500), 'error')
})

test('ART2-018: clasificación de archivos al empezar; binarios siempre por el importador del servidor', () => {
  assert.deepEqual(classifyStartFile('a.xlsx', 100), { mode: 'import', type: 'sheet' }); assert.deepEqual(classifyStartFile('a.docx', 100), { mode: 'import', type: 'docs' })
  assert.deepEqual(classifyStartFile('a.PDF', 100), { mode: 'import', type: 'docs' }); assert.deepEqual(classifyStartFile('a.pptx', 100), { mode: 'import', type: 'slides' })
  assert.deepEqual(classifyStartFile('a.csv', 100), { mode: 'text' }); assert.deepEqual(classifyStartFile('a.csv', 100, { asArtifact: true }), { mode: 'import', type: 'sheet' })
  assert.deepEqual(classifyStartFile('a.exe', 1), { error: 'type' }); assert.deepEqual(classifyStartFile('a.xlsx', IMPORT_MAX + 1), { error: 'size' })
  assert.equal(startFileText('a.docx', 'x').error, 'type')            // el camino de texto no cambia: el binario no se lee como texto
})

test('ART2-018: cuerpo de importación y resumen del informe', async () => {
  const u = new Uint8Array(100000).map((_, i) => i % 251)
  assert.equal(Buffer.from(toBase64(u), 'base64').equals(Buffer.from(u)), true)
  assert.deepEqual(Object.keys(importBody('a.xlsx', u)), ['name', 'data_b64', 'title', 'dry'])
  const s = importSummary({ dropped: [{ code: 'macro', where: 'xl/vbaProject.bin', detail: 'x', count: 1 }, { code: 'external_link', where: 'rels', detail: '', count: 3 }], warnings: [{ code: 'truncated', where: 'H', detail: '', count: 1 }] })
  assert.equal(s.dropped, 4); assert.equal(s.warnings, 1); assert.deepEqual(s.codes, ['macro', 'external_link', 'truncated'])
  let visto
  const file = { name: 'a.xlsx', size: 3, arrayBuffer: async () => new Uint8Array([1, 2, 3]).buffer }
  const ok = await importFile(file, { fetchFn: async (url, init) => { visto = [url, JSON.parse(init.body)]; return { ok: true, json: async () => ({ artifact: { id: 'x' }, report: {} }) } } })
  assert.equal(visto[0], '/api/art/import'); assert.equal(visto[1].name, 'a.xlsx'); assert.equal(ok.artifact.id, 'x')
  await assert.rejects(importFile(file, { fetchFn: async () => ({ ok: false, status: 422, json: async () => ({ error: 'zip_bomb', detail: 'x' }) }) }), (e) => e.code === 'zip_bomb')
  await assert.rejects(importFile({ ...file, name: 'a.exe' }), (e) => e.code === 'type')
})

test('W4: sheetSelectionRef lleva la pestaña en hojas v2 y no en v1; rechaza lo que queda fuera', async () => {
  const { sheetSelectionRef } = await import('../src/artifacts/sheet/sheetgrid.js')
  const v2 = { sheets: [{ name: 'Ventas', columns: 3, rows: [] }, { name: 'Costes', columns: 3, rows: [] }] }
  assert.deepEqual(sheetSelectionRef(v2, 'Costes', [1, 1], 7), { kind: 'range', range: 'B2', base_revision: 7, sheet: 'Costes' })
  assert.deepEqual(sheetSelectionRef(v2, 'Ventas', [[2, 2], [0, 0]], 3), { kind: 'range', range: 'A1:C3', base_revision: 3, sheet: 'Ventas' })
  assert.equal(sheetSelectionRef(v2, 'Nada', [0, 0], 1), null)
  assert.equal('sheet' in sheetSelectionRef({ columns: 2, rows: [] }, 'Hoja1', [0, 0], 1), false)
  assert.equal(sheetSelectionRef(v2, 'Ventas', [0, 26], 1), null)
  assert.equal(sheetSelectionRef(v2, 'Ventas', [500, 0], 1), null)
  assert.equal(sheetSelectionRef(v2, 'Ventas', [-1, 0], 1), null)
})
