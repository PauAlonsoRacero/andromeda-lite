// Fase 20.7 — payloads clásicos de XSS contra el render (tablas incluidas). Cualquier cambio de render debe seguir pasando esto.
import test from 'node:test'
import assert from 'node:assert/strict'
import { JSDOM } from 'jsdom'

const dom = new JSDOM('<!doctype html><html><body></body></html>')
globalThis.window = dom.window
globalThis.document = dom.window.document
const { renderMarkdown } = await import('../src/services/markdown.js')

const PAYLOADS = [
  '<script>alert(1)</script>',
  '<img src=x onerror=alert(1)>',
  '<svg onload=alert(1)>',
  '<iframe srcdoc="<script>alert(1)</script>"></iframe>',
  '<a href="javascript:alert(1)">clic</a>',
  '[clic](javascript:alert(1))',
  '[clic](data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==)',
  '<style>*{background:url(https://evil.test/x)}</style>',
  '<div style="background:url(https://evil.test/x)" onclick="alert(1)">x</div>',
  '<math><mtext><table><mglyph><style><img src=x onerror=alert(1)>',
  '<form action="https://evil.test"><input name=a><button>ok</button></form>',
  '<object data="https://evil.test/x.swf"></object>',
  '<details open ontoggle=alert(1)>x</details>',
  '<table><tr><td onmouseover="alert(1)">x</td></tr></table>',
  '| a | b |\n|---|---|\n| <script>alert(1)</script> | [x](javascript:alert(1)) |',
  '| a |\n|---|\n| <img src=//evil.test/p.gif> |',
]
const PROHIBIDO = [/<script/i, /\son\w+\s*=/i, /javascript:/i, /<iframe/i, /<svg/i, /<style/i, /<form/i, /<object/i, /<embed/i, /srcdoc/i, /evil\.test\/(?!.*img-bloqueada)/i]

for (const [i, p] of PAYLOADS.entries()) {
  test(`XSS ${i + 1}: ${p.slice(0, 40).replace(/\n/g, ' ')}`, () => {
    const h = renderMarkdown(p)
    for (const rx of PROHIBIDO) {
      if (rx.source.startsWith('evil')) { assert.ok(!/(?:href|src)="[^"]*evil\.test/i.test(h), h); continue }
      assert.ok(!rx.test(h), `${rx} en ${h}`)
    }
    // los únicos botones permitidos son los de nuestra barra de tablas
    const extra = (h.match(/<button\b[^>]*>/gi) || []).filter(b => !/data-tact="(md|sheet|csv)"/.test(b))
    assert.equal(extra.length, 0, h)
  })
}
