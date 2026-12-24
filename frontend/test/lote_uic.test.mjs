// Lote UI-C — «Crear» al estilo Claude: lógica pura del marco (zoom, título, presentar…), documento (tareas, imágenes, índice),
// presentación (tabla y gráfico), diseño (nota, lápiz, cuadrícula) y panel de datos (widgets y gráficos).
import test from 'node:test'
import assert from 'node:assert/strict'
import { ZOOMS, clampZoom, zoomStep, fitZoom, shellOf, TITLE_MENU, copyTitle, cleanTitle, designSystem, presentKey, exportGroups, startFileText, designSystemOps, chartOk } from '../src/services/artifactshell.js'
import { blocksToHtml, nodeToBlocks, isChecklist, toggleChecked, outline, imageAssetName, checklistHtml } from '../src/artifacts/docs/docmodel.js'
import { LAYOUTS, newSlide, opsLayout, setTableCell, growTable, chartFromText, chartToText, chartSpec, LIMITS } from '../src/artifacts/slides/slidemodel.js'
import { CANVAS_TOOLS, snap, noteLayers, pencilLayer, thin, pathPointsAttr, toBoard } from '../src/artifacts/design/designmodel.js'
import { sourceOk, newWidget, opSource, opAddWidget, opRemoveWidget, opWidget, widgetChart, widgetStat } from '../src/artifacts/data/datamodel.js'
import { layoutXY, layoutPie } from '../src/services/chartspec.js'
import { THEMES } from '../src/artifacts/slides/slidemodel.js'

test('marco: zoom por pasos, acotado y ajuste', () => {
  assert.equal(zoomStep(100, 1), 125); assert.equal(zoomStep(100, -1), 75); assert.equal(zoomStep(90, -1), 75)
  assert.equal(zoomStep(300, 1), 300); assert.equal(zoomStep(25, -1), 25); assert.equal(clampZoom('x'), 100); assert.equal(clampZoom(9999), ZOOMS.at(-1))
  assert.equal(fitZoom(1920, 1080, 1000, 700), 49); assert.equal(fitZoom(100, 100, 2000, 2000), 100); assert.equal(fitZoom(0, 0, 1, 1), 100)
})

test('marco: menú del título, copia y limpieza', () => {
  assert.deepEqual(TITLE_MENU, ['rename', 'duplicate', 'export', 'history', 'sep', 'delete'])
  assert.equal(copyTitle('Informe'), 'Informe (copia)')
  assert.equal(copyTitle('Informe (copia)', 'copia', ['Informe (copia)']), 'Informe (copia 2)')
  assert.equal(copyTitle('x'.repeat(200)).length, 120)
  assert.equal(cleanTitle('  a   b \n c '), 'a b c'); assert.equal(cleanTitle('   '), '')
  assert.equal(shellOf('slides').chat, true); assert.equal(shellOf('docs').chat, false); assert.deepEqual(shellOf('zzz').pill, [])
})

test('marco: sistemas de diseño = temas del servidor; presentar con teclado; exportar ordenado; archivo inicial', () => {
  for (const id of ['claro', 'oscuro', 'sobrio']) assert.equal(designSystem(id).primary, THEMES[id].primary)
  assert.equal(designSystem('nada'), null)
  assert.equal(presentKey(0, 3, 'ArrowRight'), 1); assert.equal(presentKey(2, 3, ' '), 2); assert.equal(presentKey(0, 3, 'ArrowLeft'), 0)
  assert.equal(presentKey(1, 3, 'End'), 2); assert.equal(presentKey(1, 3, 'Escape'), 'exit'); assert.equal(presentKey(1, 3, 'a'), null)
  assert.deepEqual(exportGroups(['md', 'html', 'docx', 'pdf']), ['docx', 'pdf', 'md', 'html'])
  assert.equal(startFileText('a.exe', 'x').error, 'type'); assert.equal(startFileText('a.md', '  ').error, 'empty')
  const r = startFileText('notas.MD', 'y'.repeat(300000)); assert.equal(r.truncated, true); assert.equal(r.text.length, 200000)
})

/* nodo DOM mínimo para nodeToBlocks */
const el = (name, kids = [], attrs = {}) => ({ nodeType: 1, nodeName: name, childNodes: kids, getAttribute: (k) => attrs[k] ?? null, get textContent() { return kids.map((k) => k.textContent).join('') } })
const tx = (s) => ({ nodeType: 3, textContent: s })

test('documento: lista de tareas ida y vuelta, marcar y vacía', () => {
  const blocks = [{ type: 'list', items: [{ text: 'Hecho', checked: true }, { text: 'Falta', checked: false }] }]
  assert.ok(isChecklist(blocks[0])); assert.ok(!isChecklist({ type: 'list', items: ['a'] }))
  const html = blocksToHtml(blocks)
  assert.match(html, /<ul data-check="1"><li data-checked="true">Hecho<\/li><li data-checked="false">Falta<\/li><\/ul>/)
  const root = el('DIV', [el('UL', [el('LI', [tx('Hecho')], { 'data-checked': 'true' }), el('LI', [tx('Falta')], { 'data-checked': 'false' })], { 'data-check': '1' })])
  assert.deepEqual(nodeToBlocks(root), blocks)
  assert.deepEqual(toggleChecked(blocks, 0, 1)[0].items[1], { text: 'Falta', checked: true })
  assert.equal(blocks[0].items[1].checked, false)                                   // no muta
  const vacia = el('DIV', [el('UL', [el('LI', [], { 'data-checked': 'false' })], { 'data-check': '1' })])
  assert.deepEqual(nodeToBlocks(vacia), [{ type: 'list', items: [{ text: '', checked: false }] }])
  assert.match(checklistHtml(), /data-check/)
})

test('documento: imágenes como assets, índice de encabezados y nombres libres', () => {
  const b = [{ type: 'heading', level: 1, text: 'Uno' }, { type: 'image', path: 'img-1.png', alt: 'Gráfico "a"' }, { type: 'heading', level: 5, text: '**Dos**' }]
  const html = blocksToHtml(b, { assetUrl: (p) => `/api/art/x/assets/${p}` })
  assert.match(html, /<figure contenteditable="false" class="doc-keep doc-img" data-img="img-1.png" data-alt="Gráfico &quot;a&quot;"><img src="\/api\/art\/x\/assets\/img-1.png" alt="Gráfico &quot;a&quot;"><\/figure>/)
  const fig = el('DIV', [el('FIGURE', [], { 'data-img': 'img-1.png', 'data-alt': 'G' }), el('P', [tx('fin')])])
  assert.deepEqual(nodeToBlocks(fig), [{ type: 'image', path: 'img-1.png', alt: 'G' }, { type: 'paragraph', text: 'fin' }])
  assert.match(blocksToHtml(b), /data-keep="1" class="doc-keep">Gráfico/)            // sin URL de assets: marcador de texto
  assert.deepEqual(nodeToBlocks(el('DIV', [el('HR')])), [{ type: 'page_break' }])
  assert.deepEqual(outline(b), [{ i: 0, level: 1, text: 'Uno' }, { i: 2, level: 3, text: 'Dos' }])
  assert.equal(imageAssetName('Foto.JPG', [{ name: 'img-1.jpg' }]), 'img-2.jpg'); assert.equal(imageAssetName('a.svg'), null)
})

test('presentación: tabla y gráfico', () => {
  assert.ok(LAYOUTS.includes('table') && LAYOUTS.includes('chart'))
  const s = newSlide('table'); assert.equal(s.table.header.length, 3)
  let t = setTableCell(s.table, 0, 1, 'x'.repeat(200)); assert.equal(t.rows[0][1].length, LIMITS.cell); assert.equal(s.table.rows[0][1], '')
  t = setTableCell(t, -1, 4, 'E'); assert.equal(t.header[4], 'E')
  assert.equal(setTableCell(t, 99, 0, 'z').rows.length, t.rows.length)
  assert.equal(growTable(t, 'row').rows.length, 3); assert.equal(growTable(t, 'col').header.length, 6)
  let big = { header: Array(8).fill('h'), rows: Array(12).fill(0).map(() => Array(8).fill('')) }
  assert.equal(growTable(big, 'row'), null); assert.equal(growTable(big, 'col'), null)
  const c = chartFromText('Ene, 10\nFeb; 12,5\nbasura\nMar\t-3', 'line')
  assert.deepEqual(c.categories, ['Ene', 'Feb', 'Mar']); assert.deepEqual(c.series[0].values, [10, 12.5, -3]); assert.equal(c.kind, 'line')
  assert.equal(chartToText(c), 'Ene, 10\nFeb, 12.5\nMar, -3')
  assert.equal(chartFromText('a,1', 'radar').kind, 'bar')
  assert.ok(layoutXY(chartSpec(c)).series[0].d.startsWith('M'))
  assert.deepEqual(opsLayout({ layout: 'bullets', title: 'x', bullets: [] }, 2, 'chart').map((o) => o.path), ['/slides/2/layout', '/slides/2/chart'])
})

test('diseño: herramientas, cuadrícula, nota y lápiz', () => {
  assert.deepEqual(CANVAS_TOOLS.slice(0, 2), ['select', 'hand'])
  assert.equal(snap(37, true), 48); assert.equal(snap(37.4, false), 37)
  const board = { width: 1000, height: 1000, layers: [{ id: 'note-1' }] }
  const [r, t] = noteLayers(board)
  assert.equal(r.id, 'note-2'); assert.equal(r.fill, '#fff3bf'); assert.ok(t.x > r.x && t.y > r.y && t.x + t.w < r.x + r.w)
  assert.equal(pencilLayer(board, [[5, 5]]), null)
  const p = pencilLayer(board, [[100, 100], [200, 200], [300, 100]], 'red', 6)
  assert.deepEqual([p.x, p.y, p.w, p.h, p.stroke, p.type], [100, 100, 200, 100, '#111111', 'path'])
  assert.deepEqual(p.points, [0, 0, 500, 1000, 1000, 0])
  assert.equal(pathPointsAttr(p), '100,100 200,200 300,100')
  assert.equal(thin(Array.from({ length: 2000 }, (_, i) => [i, i]), 500).length, 500)
  const big = pencilLayer(board, Array.from({ length: 3000 }, (_, i) => [i % 900, (i * 7) % 900]))
  assert.ok(big.points.length <= 1000 && big.points.every((v) => v >= 0 && v <= 1000))
  assert.deepEqual(toBoard(150, 250, { left: 50, top: 50 }, 0.5), [200, 400])
})

test('panel: fuente local, widgets y gráficos desde el resultado', () => {
  assert.ok(sourceOk('datos/ventas.csv')); assert.ok(!sourceOk('https://x/y.csv')); assert.ok(!sourceOk('a.exe')); assert.equal(opSource('x.txt'), null)
  const w = newWidget([{ id: 'w1' }], 'stat'); assert.equal(w.id, 'w2'); assert.match(w.sql, /COUNT/)
  assert.equal(opAddWidget(Array(12).fill({}), w), null); assert.equal(opRemoveWidget([{}], 0), null)
  assert.equal(opWidget(0, 'sql', 'DROP TABLE data'), null); assert.equal(opWidget(0, 'kind', 'radar'), null)
  assert.deepEqual(opWidget(1, 'sql', ' select 1 '), { op: 'add', path: '/widgets/1/sql', value: 'select 1' })
  const res = { kind: 'bar', title: 'Ventas', columns: ['mes', 'a', 'b', 'nota'], rows: [['ene', 1, 2, 'x'], ['feb', 3, null, 'y']] }
  const spec = widgetChart(res)
  assert.deepEqual(spec.labels, ['ene', 'feb']); assert.deepEqual(spec.series.map((s) => s.name), ['a', 'b']); assert.deepEqual(spec.series[1].values, [2, 0])
  assert.ok(layoutXY(spec).series.length === 2)
  const pie = widgetChart({ ...res, kind: 'pie' }); assert.equal(pie.series.length, 1); assert.equal(layoutPie(pie).length, 2)
  assert.equal(widgetChart({ ...res, kind: 'table' }), null); assert.equal(widgetChart({ ...res, rows: [] }), null)
  assert.equal(widgetChart({ kind: 'bar', columns: ['t'], rows: [['a']] }), null)
  assert.deepEqual(widgetStat({ columns: ['n', 'total'], rows: [['x', 42]] }), { value: 42, label: 'total' })
})

test('marco: sistema de diseño → parches por tipo', () => {
  const ds = designSystem('oscuro')
  assert.deepEqual(designSystemOps('slides', {}, ds), [{ op: 'add', path: '/theme', value: { primary: '#74C0FC', background: '#111827', text: '#F3F4F6' } }])
  const c = { artboards: [{ layers: [] }, { kind: 'html' }, { layers: [{}] }] }
  assert.deepEqual(designSystemOps('design', c, ds).map((o) => o.path), ['/artboards/0/background', '/artboards/2/background'])
  assert.deepEqual(designSystemOps('docs', c, ds), []); assert.deepEqual(designSystemOps('slides', c, null), [])
})

test('marco: chartOk decide si ChartBlock puede dibujar', () => {
  assert.ok(chartOk({ type: 'bar', labels: ['a'], series: [{ values: [1] }] }))
  assert.ok(!chartOk({ type: 'line', labels: ['a'], series: [{ values: [1] }] }))
  assert.ok(!chartOk({ type: 'bar', labels: [], series: [{ values: [] }] }))
  assert.ok(!chartOk({ type: 'bar', labels: ['a', 'b'], series: [{ values: [1] }] }))
  assert.ok(!chartOk({ type: 'pie', labels: ['a'], series: [{ values: [0] }] }))
  assert.ok(chartOk(chartSpec(chartFromText('a,1\nb,2', 'pie'))))
})

import { lastActivity, listProjects, projectName } from '../src/services/projectview.js'
test('proyectos: actividad, búsqueda sin acentos y orden', () => {
  const convs = [{ id: 'c1', updatedAt: '2026-11-20T10:00:00Z' }, { id: 'c2', updatedAt: '2026-11-22T10:00:00Z' }]
  const ps = [
    { id: 'a', name: 'Zeta', createdAt: '2026-11-01T00:00:00Z', conversationIds: ['c1'] },
    { id: 'b', name: 'alfa', description: 'Campaña de diseño', createdAt: '2026-10-01T00:00:00Z', conversationIds: ['c2'] },
    { id: 'c', name: 'Medio', instructions: 'Usa SQL', createdAt: '2026-11-21T00:00:00Z' },
  ]
  assert.equal(lastActivity(ps[1], convs), Date.parse('2026-11-22T10:00:00Z'))
  assert.equal(lastActivity({}, convs), 0)
  assert.deepEqual(listProjects(ps, '', 'recent', convs).map((p) => p.id), ['b', 'c', 'a'])
  assert.deepEqual(listProjects(ps, '', 'name').map((p) => p.id), ['b', 'c', 'a'])
  assert.deepEqual(listProjects(ps, 'CAMPANA').map((p) => p.id), ['b'])
  assert.deepEqual(listProjects(ps, 'sql').map((p) => p.id), ['c'])
  assert.deepEqual(listProjects(null), [])
  assert.equal(projectName('  Mi   proyecto '), 'Mi proyecto'); assert.equal(projectName('x'.repeat(99)).length, 80); assert.equal(projectName(' '), '')
})

import { EXPORT_FORMATS, importSummary, looksPortable } from '../src/services/memoryport.js'
test('memoria: formatos de exportación, resumen de importación y detección del formato abierto', () => {
  assert.deepEqual(EXPORT_FORMATS.map((f) => f.id), ['v2', 'json', 'md'])
  const s = importSummary([{ id: 'a', status: 'new' }, { id: 'b', status: 'contradiction' }, { id: 'c', status: 'same' }, { id: 'd', status: 'tombstoned' }])
  assert.deepEqual([s.new, s.contradiction, s.same, s.skipped, s.total], [1, 1, 1, 1, 4]); assert.deepEqual(s.ids, ['a', 'b'])
  assert.equal(importSummary(null).total, 0)
  assert.ok(looksPortable('---\nandromeda_memory: 2\nentries: 1\n---\n')); assert.ok(!looksPortable('hola'))
})
