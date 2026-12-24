import test from 'node:test'
import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'
const dom = new JSDOM('<!doctype html><html><body></body></html>')
globalThis.window = dom.window; globalThis.document = dom.window.document
const { protegerMatematicas, restaurarMatematicas, pareceFormula, typesetMath, resetKatex } = await import('../src/services/math.js')
const { renderMarkdown } = await import('../src/services/markdown.js')

test('detecta fórmulas en línea y en bloque', () => {
  assert.equal(protegerMatematicas('Sea $x^2 + 1$ y $$\\int_0^1 x\\,dx$$ y \\(a_i\\) y \\[b\\]').items.length, 4)
})
test('el dinero no es una fórmula', () => {
  for (const s of ['Cuesta $5 y $10 en total', 'Pagué $5.50 hoy', 'de $ 5 a $ 10', 'US$5 y $6', 'tengo $100']) assert.equal(protegerMatematicas(s).items.length, 0, s)
  assert.equal(pareceFormula('10'), false); assert.equal(pareceFormula('x'), true)
})
test('no toca el código', () => {
  assert.equal(protegerMatematicas('`$x^2$` y\n```\n$$a$$\n```').items.length, 0)
  assert.equal(protegerMatematicas('echo "$HOME y $PATH"').items.length, 0)
})
test('el pipeline devuelve el TeX escapado y la lista de DOMPurify no cambia', () => {
  const h = renderMarkdown('Sea $x^2$ y $$\\frac{a}{b}$$')
  assert.ok(h.includes('<span class="math-i">x^2</span>')); assert.ok(h.includes('class="math-d"'))
  assert.ok(!/style=|onerror|<script/i.test(h))
})
test('XSS dentro de una fórmula queda como texto', () => {
  for (const p of ['$<img src=x onerror=alert(1)>$', '$$<script>alert(1)</script>$$', '\\(<svg onload=alert(1)>\\)', '$x" onmouseover="alert(1)$']) {
    const h = renderMarkdown(p)
    const d = new JSDOM('<body></body>').window.document; d.body.innerHTML = h
    assert.equal(d.querySelectorAll('img,script,svg,[onerror],[onload],[onmouseover]').length, 0, p)
  }
})
test('sin fórmulas no se carga KaTeX; con fórmulas se llama al cargador una vez y se renderiza con trust:false', async () => {
  let cargas = 0, args = null
  const loader = async () => { cargas++; return { render: (tex, el, o) => { args = o; el.textContent = 'OK:' + tex } } }
  const vacio = document.createElement('div'); vacio.innerHTML = '<p>hola</p>'
  assert.equal(await typesetMath(vacio, loader), 0); assert.equal(cargas, 0)
  const el = document.createElement('div'); el.innerHTML = renderMarkdown('$x^2$ y $$y$$')
  assert.equal(await typesetMath(el, loader), 2); assert.equal(cargas, 1)
  assert.equal(args.trust, false); assert.equal(args.throwOnError, false)
  assert.equal(await typesetMath(el, loader), 0)             // no repite lo ya renderizado
})
test('si KaTeX falla se conserva el TeX como texto', async () => {
  resetKatex()
  const el = document.createElement('div'); el.innerHTML = renderMarkdown('$x^2$')
  await typesetMath(el, async () => ({ render: () => { throw new Error('x') } }))
  assert.equal(el.textContent.trim(), 'x^2')
})
test('restaurar sin elementos no cambia el HTML', () => assert.equal(restaurarMatematicas('<p>a</p>', []), '<p>a</p>'))
