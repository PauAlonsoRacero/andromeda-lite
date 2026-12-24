/** E15: la barra de diseño por dentro. Nada de aquí llama al modelo: son operaciones sobre el contenido. */
import test from 'node:test'
import assert from 'node:assert/strict'
import { merge, designable, paintSlide, slideOps, sameField, paintBoard, sameLayer, pageMessage, pageEdit, pageVars, rgbHex, swatchList, inGuide } from '../src/artifacts/studio/designmode.js'
import { isThemed } from '../src/artifacts/slides/slidemodel.js'

const deck = [{ layout: 'title', title: 'Uno', subtitle: 'x' }, { layout: 'bullets', title: 'Dos', bullets: ['a'] }]

test('los cambios se juntan y el tamaño se acumula sin tocar el borrador anterior', () => {
  const a = merge({}, ['0/title'], { scale: 1.1 }), b = merge(a, ['0/title', '1/title'], { scale: 1.1, color: 'accent' })
  assert.equal(a['0/title'].scale, 1.1)
  assert.deepEqual(b['0/title'], { scale: 1.21, color: 'accent' })
  assert.deepEqual(b['1/title'], { scale: 1.1, color: 'accent' })
})
test('una diapositiva guarda texto y aspecto, y solo se envían las que cambian', () => {
  const d = merge(merge({}, ['1/title'], { text: 'Nuevo', color: 'accent' }), ['1/slide'], { background: '#112233' })
  assert.deepEqual(slideOps(deck, d), [{ op: 'set', path: '/slides/1', value: { ...deck[1], title: 'Nuevo', look: { title: { color: 'accent' }, slide: { background: '#112233' } } } }])
  assert.equal(paintSlide(deck[0], d, 0), deck[0])
  assert.equal(isThemed({ slides: [paintSlide(deck[1], d, 1)] }), true)
})
test('«Todos los iguales» coge el mismo campo o las capas del mismo aspecto', () => {
  assert.deepEqual(sameField(deck, '0/title'), ['0/title', '1/title'])
  assert.deepEqual(sameField(deck, '1/bullets'), ['1/bullets'])
  const m = [{ layers: [{ id: 'a', type: 'text', fontSize: 20 }, { id: 'b', type: 'text', fontSize: 40 }] }, { layers: [{ id: 'c', type: 'text', fontSize: 20 }] }]
  assert.deepEqual(sameLayer(m, '0/a'), ['0/a', '1/c'])
})
test('en una mesa el color va a la propiedad de cada tipo de capa', () => {
  const m = { background: '#ffffff', layers: [{ id: 'a', type: 'rect', fill: '#000000' }, { id: 'b', type: 'text', text: 'x', fontSize: 20 }, { id: 'c', type: 'image' }] }
  const r = paintBoard(m, { '0/a': { color: '#ff0000' }, '0/b': { bold: true, scale: 2 }, '0/@': { background: '#eeeeee' } }, 0)
  assert.equal(r.background, '#eeeeee')
  assert.equal(r.layers[0].fill, '#ff0000')
  assert.deepEqual([r.layers[1].fontWeight, r.layers[1].fontSize], ['bold', 40])
  assert.equal(r.layers[2], m.layers[2])
  assert.equal(paintBoard(m, { '1/a': { color: '#ff0000' } }, 0), m)
})
test('lo que cuenta la página se comprueba: puede escribirlo cualquiera', () => {
  const el = { n: 3, tag: 'h1', leaf: true, text: 'Hola', style: { color: 'rgb(1, 2, 3)', 'font-size': '20px' } }
  assert.equal(pageMessage({ andromeda: 'page-design', type: 'pick', add: false, el }).el.n, 3)
  for (const m of [null, 'x', { type: 'pick', el }, { andromeda: 'page-design', type: 'pick', el: { ...el, n: '3' } }, { andromeda: 'page-design', type: 'otra' }]) assert.equal(pageMessage(m), null)
  assert.equal(rgbHex('rgb(1, 2, 3)'), '#010203')
  assert.equal(rgbHex('rgba(0, 0, 0, 0)'), '')
})
test('en una página se usa la variable del tema si ese color la tiene', () => {
  const vars = pageVars('<style>:root{--primary:#12406e}</style>'), el = { n: 1, leaf: false, style: { 'font-size': '20px', padding: '0px' } }
  assert.deepEqual(pageEdit(el, { color: '#12406E', background: '#ff0000', scale: 1.5, text: 'no' }, vars), { n: 1, style: { color: 'var(--primary)', 'background-color': '#ff0000', 'font-size': '30px' } })
})
test('los colores salen de la guía y se avisa de los de fuera', () => {
  const g = { colors: { primary: '#12406E', chart1: '#12406e', accent: '#c0392b' }, tints: ['#eeeeee'] }
  const l = swatchList(g, true)
  assert.deepEqual(l.map((x) => x.value), ['primary', 'accent', '#eeeeee'])
  assert.equal(inGuide('accent', l) && inGuide('#C0392B', l) && inGuide(undefined, l), true)
  assert.equal(inGuide('#ff00aa', l), false)
})
test('solo hay barra donde el cambio se puede guardar', () => {
  assert.equal(designable({ type: 'slides', content: { slides: deck } }, false), false)
  assert.equal(designable({ type: 'slides', content: { slides: deck } }, true), true)
  assert.equal(designable({ type: 'design', content: { artboards: [{ source: '<svg/>' }] } }), false)
  assert.equal(designable({ type: 'page', content: { html: '<p>x</p>' } }), true)
  assert.equal(designable({ type: 'docs', content: {} }), false)
})
