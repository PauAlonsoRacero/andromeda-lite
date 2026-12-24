// ART2-015 (A4): lo ÚNICO verificable sin WKWebView/WebView2/Chromium: nodeToBlocks normaliza las variantes de marcado que producen
// los motores con execCommand (b/strong, i/em, span con estilo) al MISMO `blocks`. NO sustituye la prueba en los tres motores (BLOQUEADA).
import test from 'node:test'
import assert from 'node:assert/strict'
import { nodeToBlocks } from '../src/artifacts/docs/docmodel.js'

const txt = (t) => ({ nodeType: 3, nodeName: '#text', textContent: t, childNodes: [] })
const el = (name, attrs = {}, kids = []) => ({ nodeType: 1, nodeName: name.toUpperCase(), childNodes: kids, textContent: kids.map((k) => k.textContent).join(''), getAttribute: (k) => (k in attrs ? attrs[k] : null) })
const para = (inner) => ({ childNodes: [el('p', {}, inner)] })

test('negrita: <b>, <strong> y span font-weight dan el mismo bloque', () => {
  const want = [{ type: 'paragraph', text: 'a **b** c' }]
  for (const bold of [el('b', {}, [txt('b')]), el('strong', {}, [txt('b')]), el('span', { style: 'font-weight: bold' }, [txt('b')]), el('span', { style: 'font-weight:700;' }, [txt('b')])])
    assert.deepEqual(nodeToBlocks(para([txt('a '), bold, txt(' c')])), want)
})
test('cursiva: <i>, <em> y span font-style dan el mismo bloque', () => {
  const want = [{ type: 'paragraph', text: 'x *y* z' }]
  for (const it of [el('i', {}, [txt('y')]), el('em', {}, [txt('y')]), el('span', { style: 'font-style: italic' }, [txt('y')])])
    assert.deepEqual(nodeToBlocks(para([txt('x '), it, txt(' z')])), want)
})
test('texto suelto en raíz y <div> en lugar de <p> (WebKit tras Enter) = párrafos', () => {
  assert.deepEqual(nodeToBlocks({ childNodes: [txt('uno'), el('div', {}, [txt('dos')])] }), [{ type: 'paragraph', text: 'uno' }, { type: 'paragraph', text: 'dos' }])
})
test('espacios de no separación y <br> final no ensucian el bloque', () => {
  assert.deepEqual(nodeToBlocks(para([txt('hola mundo'), el('br')])), [{ type: 'paragraph', text: 'hola mundo' }])
})
