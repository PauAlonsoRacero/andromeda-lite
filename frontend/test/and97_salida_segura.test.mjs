// AND-97 — render seguro de salida: cuenta peticiones salientes contra un servidor local real + enlaces con datos + editor de documentos.
// Ejecutar: node --test test/and97_salida_segura.test.mjs
import { test, before, after } from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import jsdomPkg from 'jsdom'
const { JSDOM } = jsdomPkg

let hits = []
let server, base

const dom = new JSDOM('<!doctype html><html><body></body></html>', { resources: 'usable', runScripts: 'dangerously', pretendToBeVisual: true })
globalThis.window = dom.window
globalThis.document = dom.window.document

before(async () => {
  server = http.createServer((req, res) => { hits.push(req.url); res.writeHead(200, { 'content-type': 'text/plain' }); res.end('x') })
  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => {
      server.off('error', reject)
      resolve()
    })
  })
  base = `http://127.0.0.1:${server.address().port}`
})
after(() => server.close())

const { renderMarkdown, enlaceSospechoso, sanitizeEditorHtml } = await import('../src/services/markdown.js')
const { blocksToHtml } = await import('../src/artifacts/docs/docmodel.js')
const espera = (ms) => new Promise((r) => setTimeout(r, ms))

async function pintar(html) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  el.innerHTML = html
  await espera(150)
  return el
}

test('ninguna carga automática llega al servidor (img, iframe, script, link, object, embed, video, svg, meta, css)', async () => {
  const u = (p) => `${base}/${p}?d=SECRETO`
  const md = [
    `![a](${u('md-img')})`, `<img src="${u('raw-img')}">`, `<img src="x" srcset="${u('srcset')} 2x">`,
    `<iframe src="${u('iframe')}"></iframe>`, `<script src="${u('script')}"></script>`, `<link rel="stylesheet" href="${u('css')}">`,
    `<object data="${u('object')}"></object>`, `<embed src="${u('embed')}">`, `<video poster="${u('poster')}" src="${u('video')}"></video>`,
    `<svg><image href="${u('svg')}"/></svg>`, `<meta http-equiv="refresh" content="0;url=${u('meta')}">`,
    `<style>@import url(${u('import')}); body{background:url(${u('bg')})}</style>`, `<div style="background:url(${u('inline')})">x</div>`,
    `<input type="image" src="${u('input')}">`, `<form action="${u('form')}"><button>x</button></form>`,
  ].join('\n\n')
  hits = []
  const h = renderMarkdown(md)
  const el = await pintar(h)
  assert.deepEqual(hits, [], `peticiones al servidor: ${hits}`)
  assert.ok(!el.innerHTML.includes('SECRETO') || el.querySelectorAll('a[href]').length === 0, el.innerHTML)
  assert.equal(el.querySelectorAll('img, iframe, script, link, object, embed, video, svg, meta, style, form, input').length, 0, el.innerHTML)
})

test('espías de red (fetch, XMLHttpRequest, Image, sendBeacon) no se invocan al renderizar', async () => {
  let n = 0
  const w = window
  w.fetch = () => { n++; return Promise.resolve() }
  const X = w.XMLHttpRequest.prototype.open; w.XMLHttpRequest.prototype.open = function () { n++; return X.apply(this, arguments) }
  const I = w.Image; w.Image = function () { n++; return new I() }
  w.navigator.sendBeacon = () => { n++; return true }
  const el = await pintar(renderMarkdown(`![x](${base}/leak?d=1)\n\n<img src="${base}/p.gif?d=2" onerror="fetch('${base}/e')">\n\n[ok](https://example.org/a)`))
  assert.equal(n, 0)
  assert.equal(el.querySelectorAll('a').length, 1)
})

test('enlace con parámetros largos o sensibles pierde el enlace activo y muestra la URL completa', () => {
  const largos = [
    `https://evil.test/?d=${'A'.repeat(60)}`,
    `https://evil.test/p?${Array.from({ length: 12 }, (_, i) => `k${i}=vvvvvvvv`).join('&')}`,
    'https://evil.test/p?token=abc', 'https://evil.test/p?api_key=1', 'https://evil.test/p#access_token=zzz',
  ]
  for (const url of largos) {
    assert.ok(enlaceSospechoso(url), url)
    const h = renderMarkdown(`[ver](${url})`)
    assert.ok(!/<a[\s>]/i.test(h), h)
    assert.ok(!/href=/i.test(h), h)
    assert.ok(h.includes('enlace-bloqueado'), h)
    const txt = new JSDOM(h).window.document.body.textContent
    assert.ok(txt.includes(new URL(url).href) || txt.includes(url), `URL completa visible: ${txt}`)
  }
})

test('enlaces normales siguen activos', () => {
  for (const url of ['https://example.org/a?b=1', 'https://example.org/docs#seccion', 'mailto:a@b.es', '/api/files/raw?path=a.md', '#ancla']) {
    assert.ok(!enlaceSospechoso(url), url)
    const h = renderMarkdown(`[x](${url})`)
    assert.ok(/<a [^>]*href=/.test(h), `${url} -> ${h}`)
  }
})

test('editor de documentos: blocksToHtml + saneado no deja nada ejecutable ni remoto', async () => {
  const blocks = [
    { type: 'paragraph', text: `<img src=x onerror=alert(1)> <script>1</script> **b**` },
    { type: 'image', path: 'a.png', alt: `"><img src="${base}/alt" onerror="x">` },
    { type: 'table', header: ['<iframe src="x">'], rows: [['<a href="javascript:1">x</a>']] },
    { type: 'list', items: [{ text: '<svg onload=1>', checked: true }] },
  ]
  const html = sanitizeEditorHtml(blocksToHtml(blocks, { assetUrl: (n) => `/api/art/abc/assets/${encodeURIComponent(n)}` }))
  hits = []
  const el = await pintar(html)
  assert.deepEqual(hits, [])
  // El texto escapado puede contener «onerror» como TEXTO; lo que cuenta es la estructura del DOM.
  assert.equal(el.querySelectorAll('script, iframe, svg, a, object, embed, link, style').length, 0, el.innerHTML)
  assert.deepEqual([...el.querySelectorAll('img')].map((i) => i.getAttribute('src')), ['/api/art/abc/assets/a.png'])
  for (const n of el.querySelectorAll('*')) assert.ok(![...n.attributes].some((a) => /^on/i.test(a.name)), n.outerHTML)
  assert.ok(el.querySelector('figure img')?.getAttribute('src').startsWith('/api/art/'), el.innerHTML)
  assert.ok(el.querySelector('[contenteditable="false"]'), 'los marcadores no editables se conservan')
  assert.ok(el.querySelector('b'), 'el formato en línea se conserva')
})

test('editor: una imagen remota inyectada se sustituye, no se carga', async () => {
  hits = []
  const el = await pintar(sanitizeEditorHtml(`<figure><img src="${base}/x?d=S"></figure>`))
  assert.deepEqual(hits, [])
  assert.equal(el.querySelectorAll('img').length, 0)
})
