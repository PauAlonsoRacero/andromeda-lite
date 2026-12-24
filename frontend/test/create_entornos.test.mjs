// Entornos de «Crear»: documento tipo Word (docmodel), presentación (slidemodel) y diseño tipo Canva (designmodel). Lógica pura.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { blocksToHtml, nodeToBlocks, inlineToHtml, tableHtml, stats } from '../src/artifacts/docs/docmodel.js'
import { LAYOUTS, LIMITS, THEMES, themeName, newSlide, linesToItems, itemsToLines, opText, opSet, opAdd, opDuplicate, opDelete, opsLayout, opTheme, imageOk as slideImageOk } from '../src/artifacts/slides/slidemodel.js'
import { TOOLS, SIZES, newLayer, freeId, opAddLayer, opsProps, opsReorder, opDuplicateLayer, opBackground, moved, resized, fitScale, clampNum, textAnchor, textX, imageOk } from '../src/artifacts/design/designmodel.js'
import { formatsOf, ARTIFACT_TYPES } from '../src/artifacts/registry.js'

// Nodo DOM mínimo para nodeToBlocks
const el = (name, kids = [], attrs = {}) => ({ nodeType: 1, nodeName: name, childNodes: kids, getAttribute: (k) => attrs[k] ?? null, get textContent() { return kids.map((k) => k.textContent).join('') } })
const tx = (s) => ({ nodeType: 3, nodeName: '#text', textContent: s, childNodes: [] })

test('documento: bloques → HTML escapa y conserva formato en línea', () => {
  const html = blocksToHtml([{ type: 'heading', level: 1, text: 'Hola <b>' }, { type: 'paragraph', text: '**fuerte** y *suave*' }])
  assert.match(html, /<h1>Hola &lt;b&gt;<\/h1>/)
  assert.equal(inlineToHtml('**a** `b`'), '<b>a</b> <code>b</code>')
  assert.equal(blocksToHtml([]), '<p><br></p>')
})

test('documento: editor → bloques (título, lista, tabla, código) y nunca vacío', () => {
  const root = el('ARTICLE', [
    el('H2', [tx('Título')]), el('P', [tx('Uno '), el('B', [tx('dos')])]),
    el('UL', [el('LI', [tx('a')]), el('LI', [tx('b')])]),
    el('TABLE', [el('TBODY', [el('TR', [el('TH', [tx('Mes')]), el('TH', [tx('N')])]), el('TR', [el('TD', [tx('Ene')]), el('TD', [tx('3')])])])]),
    el('PRE', [tx('x = 1')]),
  ])
  const b = nodeToBlocks(root)
  assert.deepEqual(b.map((x) => x.type), ['heading', 'paragraph', 'list', 'table', 'code'])
  assert.equal(b[1].text, 'Uno **dos**')
  assert.deepEqual(b[3].header, ['Mes', 'N']); assert.deepEqual(b[3].rows, [['Ene', '3']])
  assert.deepEqual(nodeToBlocks(el('ARTICLE', [])), [{ type: 'paragraph', text: '' }])
  assert.match(tableHtml(2, 2), /<th>Columna 2<\/th>/)
  assert.equal(stats([{ type: 'paragraph', text: 'tres palabras aquí' }]).words, 3)
})

test('presentación: diapositivas nuevas válidas para cada layout', () => {
  for (const l of LAYOUTS) { const s = newSlide(l); assert.equal(s.layout, l); assert.ok(s.title) }
  assert.deepEqual(linesToItems('- uno\n\n• dos\n tres '), ['uno', 'dos', 'tres'])
  assert.equal(linesToItems(Array(20).fill('x').join('\n')).length, LIMITS.bullets)
  assert.equal(itemsToLines(['a', 'b']), 'a\nb')
})

test('presentación: operaciones acotadas al esquema', () => {
  const sl = [newSlide('title')]
  assert.equal(opText(0, 'title', 'x'.repeat(500)).value.length, LIMITS.title)
  assert.equal(opSet(0, 'bullets', ['a']).op, 'add')                         // add crea o sustituye el campo
  assert.deepEqual(opAdd(sl, 'bullets', 0).path, '/slides/1')
  assert.equal(opAdd(Array(60).fill(sl[0]), 'bullets'), null)
  assert.equal(opDelete(sl, 0), null)                                         // nunca la última
  assert.equal(opDuplicate(sl, 0).path, '/slides/1')
  const ops = opsLayout({ layout: 'title', title: 't' }, 0, 'two_columns')
  assert.deepEqual(ops.map((o) => o.path), ['/slides/0/layout', '/slides/0/left', '/slides/0/right'])
  assert.deepEqual(opsLayout({ layout: 'title', title: 't' }, 0, 'nada'), [])
  assert.deepEqual(opTheme('oscuro').value, THEMES.oscuro); assert.equal(opTheme('x'), null)
  assert.equal(themeName(THEMES.sobrio), 'sobrio'); assert.equal(themeName({ primary: '#000000', background: '#000000' }), 'personalizado')
  assert.ok(slideImageOk('data:image/png;base64,AAAA')); assert.ok(!slideImageOk('data:text/html;base64,AAAA'))
})

test('diseño: capas nuevas dentro del lienzo, ids únicos', () => {
  const board = { width: 1080, height: 1080, layers: [{ id: 'rect-1', type: 'rect' }] }
  for (const tool of TOOLS) {
    const l = newLayer(tool, board, 'data:image/png;base64,AAAA')
    assert.equal(l.type, tool); assert.ok(l.x >= 0 && l.x + l.w <= 1080 && l.y >= 0 && l.y + l.h <= 1080)
  }
  assert.equal(freeId(board.layers, 'rect'), 'rect-2')
  assert.deepEqual(Object.keys(SIZES), ['post', 'historia', 'a4', 'presentacion'])
})

test('diseño: propiedades validadas y acotadas', () => {
  const ops = opsProps(0, 2, { x: 99999, opacity: 1.7, fill: 'red', color: '#00ff00', text: 'hola', font: 'comic', align: 'center', fontSize: 1 })
  const by = Object.fromEntries(ops.map((o) => [o.path.split('/').pop(), o.value]))
  assert.equal(by.x, 10000); assert.equal(by.opacity, 1); assert.equal(by.fontSize, 4)
  assert.equal(by.fill, undefined); assert.equal(by.font, undefined)          // fuera de esquema: no se manda
  assert.equal(by.color, '#00ff00'); assert.equal(by.align, 'center')
  assert.ok(ops.every((o) => o.op === 'add' && o.path.startsWith('/artboards/0/layers/2/')))
  assert.equal(clampNum('x', 'abc'), 0)
})

test('diseño: orden de capas, duplicar, fondo y límites', () => {
  const board = { width: 100, height: 100, layers: [{ id: 'a', type: 'rect', x: 0, y: 0, w: 1, h: 1 }, { id: 'b', type: 'rect', x: 0, y: 0, w: 1, h: 1 }] }
  assert.deepEqual(opsReorder(board, 0, 0, 1), [{ op: 'remove', path: '/artboards/0/layers/0' }, { op: 'add', path: '/artboards/0/layers/1', value: board.layers[0] }])
  assert.deepEqual(opsReorder(board, 0, 1, 1), [])
  assert.equal(opDuplicateLayer(board, 0, 0).value.id, 'rect-1')
  assert.equal(opBackground(0, '#123456').value, '#123456'); assert.equal(opBackground(0, 'url(x)'), null)
  assert.equal(opAddLayer({ layers: Array(300).fill({}) }, 0, {}), null)
  assert.ok(imageOk('data:image/jpeg;base64,AAAA')); assert.ok(!imageOk('https://x.y/a.png'))
})

test('diseño: arrastrar y redimensionar según la escala del lienzo', () => {
  const l = { type: 'rect', x: 10, y: 10, w: 100, h: 50 }
  assert.deepEqual(moved(l, 50, 25, 0.5), { x: 110, y: 60 })
  assert.deepEqual(resized(l, -1000, -1000, 1), { w: 1, h: 1 })
  assert.equal(resized({ ...l, type: 'line' }, 0, -1000, 1).h, 0)
  assert.equal(fitScale(1080, 1920, 540, 960), 0.5); assert.equal(fitScale(100, 100, 1000, 1000), 1)
  assert.equal(textAnchor('right'), 'end'); assert.equal(textX({ x: 0, w: 100, align: 'center' }), 50)
})

test('registro: Diseño exporta PNG, SVG y PDF y tiene las plantillas de tamaño', () => {
  assert.deepEqual(formatsOf('design'), ['png', 'png@2x', 'png@3x', 'svg', 'pdf', 'pdf-print', 'zip', 'html', 'json'])
  const d = ARTIFACT_TYPES.find((t) => t.id === 'design')
  for (const s of ['post', 'historia', 'a4', 'presentacion']) assert.ok(d.templates.includes(s))
  assert.deepEqual(formatsOf('slides'), ['pptx', 'pdf', 'html', 'json']); assert.ok(formatsOf('docs').includes('docx'))
})
