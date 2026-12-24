// Entornos 1.2: lógica de los paneles (estilo, esquema, revisión) y de lo nuevo que dibuja cada entorno.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import * as S from '../src/artifacts/studio/studio.js'
import { blocksToHtml, nodeToBlocks, themeStyle, chartAlt } from '../src/artifacts/docs/docmodel.js'
import { mostrarCon, barStyle, tableAround, newChart, chartAt, viewOp } from '../src/artifacts/sheet/sheetgrid.js'
import { route, middle, skin, inkOn, contrast } from '../src/artifacts/whiteboard/boardmodel.js'
import { primitives, newLayer } from '../src/artifacts/design/designmodel.js'
import { widgetChart } from '../src/artifacts/data/datamodel.js'
import { exportRows, formatName } from '../src/services/artifactshell.js'
import { formatsOf } from '../src/artifacts/registry.js'

test('esquema: mover, quitar y soltar', () => {
  assert.deepEqual(S.move(['a', 'b', 'c'], 0, 2), ['b', 'c', 'a'])
  const l = ['a']; assert.equal(S.move(l, 0, 3), l)
  assert.equal(S.dropIndex(0, 2, false), 1)
  assert.equal(S.dropIndex(2, 0, true), 1)
  const bp = { sections: [{ id: 's1', title: 'A' }] }
  assert.equal(S.removeSection(bp, 's1'), bp, 'la última sección no se quita')
  assert.equal(S.patchSection(bp, 's1', { title: 'B' }).sections[0].title, 'B')
  assert.equal(bp.sections[0].title, 'A', 'no muta')
  assert.equal(S.canPlan({ type: 'data', content: {} }), false)
  assert.equal(S.canPlan({ type: 'slides', content: {} }), true)
})

test('estilo: marca nueva desde un tema y muestras con lo que falta', () => {
  const th = { id: 't', colors: { background: '#ffffff', text: '#000000', primary: '#112233', accent: '#445566' }, fonts: { heading: ['Georgia', 'serif'], body: ['Helvetica', 'x'] } }
  const b = S.newBrand(th)
  assert.equal(b.fonts.heading, 'Georgia')
  assert.deepEqual(Object.keys(S.brandBody({ ...b, name: ' X ', id: 'x', revision: 3 })).sort(), ['colors', 'fonts', 'name', 'theme'])
  assert.deepEqual(S.swatches({ theme: 't', colors: { primary: '#ff0000' } }, [th]), ['#ffffff', '#000000', '#ff0000', '#445566'])
  assert.equal(S.imageFile([{ type: 'text/plain' }]), null)
})

test('revisión: nota, orden de problemas y simulación de daltonismo que respeta el blanco', () => {
  assert.deepEqual([9, 7, 3].map((x) => S.tone(x)), ['ok', 'mid', 'bad'])
  assert.deepEqual(S.problems({ sections: [{ id: 'a', score: 9, findings: [1] }, { id: 'b', score: 4, findings: [1] }, { id: 'c', score: 1, findings: [] }] }).map((x) => x.id), ['b', 'a'])
  for (const k of S.VISIONS) for (const i of [0, 3, 6]) assert.ok(Math.abs(S.MATRIX[k].slice(i, i + 3).reduce((a, b) => a + b, 0) - 1) < 0.002, k)
})

test('diapositivas: cifras, pasos y tablas van y vuelven como texto', () => {
  const k = [{ value: '12 %', label: 'Ventas', delta: '+3' }, { value: '4', label: 'Tiendas' }]
  assert.deepEqual(S.textToKpis(S.kpisToText(k)), k)
})

test('corregir: un fallo del servidor llega como error y no como excepción', async () => {
  const r = await S.improve('x', {}, { fetchFn: async () => ({ ok: false, status: 409, json: async () => ({ detail: 'sin modelo' }) }) })
  assert.deepEqual([r.type, r.detail], ['error', 'sin modelo'])
  await assert.rejects(S.call('/x', null, { fetchFn: async () => ({ ok: false, status: 400, json: async () => ({ detail: 'no' }) }) }), /no/)
})

test('complementos: solo los que se pueden instalar', () => {
  assert.deepEqual(S.usablePacks([{ id: 'a', state: 'available' }, { id: 'b', state: 'blocked' }, { id: 'c', state: 'manual' }]).map((x) => x.id), ['a'])
})

const el = (nodeName, attrs = {}, text = '') => ({ nodeType: 1, nodeName, childNodes: text ? [{ nodeType: 3, textContent: text }] : [], textContent: text, getAttribute: (k) => attrs[k] ?? null })
test('documento: editar no se come los gráficos ni los recuadros', () => {
  const chart = { kind: 'bar', categories: ['A'], series: [{ name: 'V', values: [3] }] }
  const blocks = [{ id: 'bchart1', type: 'chart', text: 'Título', chart }, { id: 'bcall01', type: 'callout', tone: 'warning', text: 'Ojo' }]
  const html = blocksToHtml(blocks, { chartUrl: (id) => `/c/${id}` })
  assert.match(html, /<figure data-bid="bchart1"[^>]*data-keep="bchart1".*\/c\/bchart1.*alt="V: A 3"/)
  assert.match(html, /data-tone="warning">Ojo<\/p>/)
  const back = nodeToBlocks({ childNodes: [el('FIGURE', { 'data-keep': 'bchart1', 'data-bid': 'bchart1' }), el('P', { 'data-tone': 'warning', 'data-bid': 'bcall01' }, 'Ojo')] }, blocks)
  assert.deepEqual(back, blocks)
  assert.equal(nodeToBlocks({ childNodes: [el('P', { 'data-tone': 'raro' }, 'x')] })[0].type, 'paragraph')
  assert.ok(!blocksToHtml([{ type: 'chart', id: 'bchart1', text: '<img onerror=x>', chart }], { chartUrl: () => '/c' }).includes('<img onerror'))
  assert.equal(chartAlt(undefined), '')
  assert.match(themeStyle({ surface: '#eeeeee', accent: 'red;x' }), /^--doc-surface:#eeeeee$/)
})

test('hoja: formato de número sin cambiar el número, barras y gráfico de la tabla', () => {
  const s = { header_rows: 1, cols: [{}, { format: 'eur' }, { format: 'pct' }] }, v = [['Mes', 2026, 'x'], ['Enero', 1234.5, 0.125], ['Febrero', 2, 0.5]]
  assert.equal(mostrarCon(s, v, 0, 1, 'es'), '2026', 'la cabecera no lleva euros')
  assert.match(mostrarCon(s, v, 1, 1, 'es'), /^1\.234,50\s€$/)
  assert.match(mostrarCon(s, v, 1, 2, 'es'), /^12,5\s%$/)
  assert.equal(barStyle({ bar: 0.5, bar_color: 'url(x)' }), '')
  assert.match(barStyle({ bar: 0.5, bar_color: '#112233' }), /50%/)
  assert.deepEqual(tableAround(v, [9, 9]), [0, 0, 2, 2])
  assert.equal(tableAround([['a']], [0, 0]), null)
  const g = newChart(v, [1, 0], 'bar', [], s.cols)
  assert.equal(g.range, 'A1:B3', 'euros y porcentajes no comparten eje')
  assert.equal(g.at, 'A5')
  assert.equal(newChart([['a', 'b'], ['c', 'd']], [0, 0], 'bar'), null)
  assert.deepEqual(chartAt({ at: 'AA3' }, 0), [2, 26])
  assert.deepEqual(viewOp({ name: 'H' }, true, { freeze: null }), { op: 'sheet_view', sheet: 'H', freeze: null })
})

test('pizarra: el trazado vale mientras toque sus notas; si no, línea recta', () => {
  const a = { x: 0, y: 0, w: 100, h: 50 }, b = { x: 200, y: 100, w: 100, h: 50 }, points = [[100, 25], [150, 25], [150, 125], [200, 125]]
  assert.equal(route({ points }, a, b), points)
  assert.equal(route({ points }, { ...a, x: 40 }, b).length, 2)
  assert.deepEqual(middle(points), [150, 75])
  assert.equal(skin({ background: 'red' }), null)
  const k = skin({ background: '#101010', text: '#eeeeee' })
  assert.ok(k.dark && contrast(inkOn('#fff3bf', k), '#fff3bf') >= 4.5)
})

test('diseño: etiqueta e icono se descomponen como en el servidor', () => {
  const b = primitives({ id: 'e', type: 'badge', x: 0, y: 0, w: 100, h: 40, text: 'Hola' })
  assert.deepEqual(b.map((x) => x.type), ['rect', 'text'])
  const i = primitives({ id: 'i', type: 'icon', icon: 'q', x: 0, y: 0, w: 100, h: 100, color: '#ff0000' }, { q: [[0, 0, 9, 9, 0, 0], [0, 0, 5, 5]] })
  assert.deepEqual(i.map((x) => [x.closed, x.fill, x.stroke, Math.round(x.strokeWidth)]), [[true, 'none', '#ff0000', 7], [false, 'none', '#ff0000', 7]])
  assert.equal(newLayer('icon', { width: 100, height: 100, layers: [] }, 'star').icon, 'star')
})

test('datos: un dato al mes se rotula sin el día', () => {
  const w = { kind: 'line', columns: ['mes', 'v'], rows: [['2026-01-01', 1], ['2026-02-01', 2]] }
  assert.deepEqual(widgetChart(w).labels, ['2026-01', '2026-02'])
  assert.deepEqual(widgetChart({ ...w, rows: [['2026-01-01', 1], ['2026-02-03', 2]] }).labels, ['2026-01-01', '2026-02-03'])
})

test('exportar: las escalas van en el renglón de su formato y no se pierde ninguno', () => {
  for (const ty of ['docs', 'slides', 'sheet', 'data', 'design', 'whiteboard', 'page']) {
    const rows = exportRows(formatsOf(ty))
    assert.deepEqual(rows.flatMap((r) => [r.fmt, ...r.scales]).sort(), [...formatsOf(ty)].sort(), ty)
  }
  assert.equal(formatName('pdf-print', (k) => k), 'PDF · st.x_print')
  assert.equal(formatName('excalidraw', (k) => k), 'Excalidraw')
})

test('textos nuevos: los seis idiomas tienen las mismas claves y las mismas {variables}', async () => {
  const get = async (l) => (await import(`../src/i18n/art2/${l}.js`)).default
  const es = await get('es'), vars = (s) => (s.match(/\{\w+\}/g) || []).sort().join()
  for (const l of ['en', 'de', 'fr', 'zh', 'ca']) {
    const o = await get(l)
    for (const k of Object.keys(es).filter((x) => x.startsWith('st.'))) { assert.ok(o[k], `${l} ${k}`); assert.equal(vars(o[k]), vars(es[k]), `${l} ${k}`) }
  }
  const src = ['StylePanel', 'BlueprintPanel', 'QualityPanel', 'PacksPanel'].map((f) => readFileSync(new URL(`../src/artifacts/studio/${f}.jsx`, import.meta.url), 'utf8')).join('')
  for (const [, k] of src.matchAll(/ta\('(st\.[\w-]+)'/g)) assert.ok(es[k], `falta ${k}`)
})
