import { test } from 'node:test'
import assert from 'node:assert/strict'
import { blocksToHtml, nodeToBlocks } from '../src/artifacts/docs/docmodel.js'
import { JSDOM } from 'jsdom'

test('índice y nota conservan tipo e identificador tras recargar', async () => {
  const blocks = [{type:'toc',id:'b00001'}, {type:'heading',id:'b00002',level:2,text:'Hola'}, {type:'footnote',id:'b00003',text:'Hola',source:'b00002'}]
  const dom = new JSDOM('<article></article>')
  globalThis.window = dom.window
  const { sanitizeEditorHtml } = await import("../src/services/markdown.js")
  const article = dom.window.document.querySelector('article')
  article.innerHTML = sanitizeEditorHtml(blocksToHtml(blocks))
  article.firstChild.textContent = 'No se duplica'
  assert.deepEqual(nodeToBlocks(article),blocks)
})
