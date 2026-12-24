// PERF-ARCH 2 — coste de pintar un mensaje en streaming: ANTES (todo el texto re-parseado en cada fotograma) vs DESPUÉS
// (incremental sobre la última parte + partes estables con identidad). Medición, no test: `node frontend/test/perf_stream_render.bench.mjs`
// (el nombre no acaba en .test.mjs para que `node --test` no lo ejecute). Usa el markdown.js real (marked + DOMPurify en jsdom).
import { JSDOM } from 'jsdom'
const dom = new JSDOM('<!doctype html><html><body></body></html>')
globalThis.window = dom.window
globalThis.document = dom.window.document
const { renderMarkdown } = await import('../src/services/markdown.js')
const { makeIncremental, reuseParts } = await import('../src/services/incremental.js')

function renderContent(text) {                              // copia fiel de MessageBubble.renderContent
  const parts = []; const re = /```(\w*)\n?([\s\S]*?)```/g; let last = 0, m
  while ((m = re.exec(text)) !== null) {
    if (m.index > last) parts.push({ type: 'text', content: text.slice(last, m.index) })
    parts.push({ type: 'code', lang: m[1], content: m[2].trim() }); last = m.index + m[0].length
  }
  if (last < text.length) parts.push({ type: 'text', content: text.slice(last) })
  return parts
}
const parrafo = (i) => `## Sección ${i}\n\nEste es el párrafo ${i} con **negrita**, \`código en línea\` y un [enlace](https://example.com/${i}). Sigue una lista:\n\n- elemento uno\n- elemento dos\n- elemento tres\n\n`
const bloque = (i) => '```python\n' + `def f${i}(x):\n    return x * ${i}\n` + '```\n\n'
let full = ''
for (let i = 0; i < 14; i++) full += parrafo(i) + (i % 4 === 3 ? bloque(i) : '')
const FRAMES = 150, step = Math.ceil(full.length / FRAMES)
const frames = Array.from({ length: FRAMES }, (_, k) => full.slice(0, Math.min(full.length, (k + 1) * step)))

let calls = 0
const render = (x) => { calls++; return renderMarkdown(x) }

function antes() {                                          // For sobre objetos nuevos: se renderizan TODAS las partes de texto cada fotograma
  for (const text of frames) for (const p of renderContent(text)) if (p.type === 'text') render(p.content)
}
function despues() {                                        // Index + identidad estable: partes ya vistas no se tocan; la última, incremental
  let prev = [], rendered = new WeakSet(); const inc = makeIncremental(render)
  for (const text of frames) {
    const parts = prev = reuseParts(prev, renderContent(text))
    parts.forEach((p, i) => {
      if (p.type !== 'text') return
      if (i === parts.length - 1) inc(p.content)              // streaming: estable + cola
      else if (!rendered.has(p)) { rendered.add(p); render(p.content) }
    })
  }
}
const med = (f) => { const t = []; for (let i = 0; i < 5; i++) { calls = 0; const s = performance.now(); f(); t.push(performance.now() - s) } t.sort((a, b) => a - b); return { ms: +t[2].toFixed(1), parseos: calls } }
console.log(JSON.stringify({ chars: full.length, fotogramas: FRAMES, antes: med(antes), despues: med(despues) }, null, 1))
