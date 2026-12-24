/**
 * incremental.js — render incremental del texto que llega en streaming (20.1).
 * Idea: se renderiza como Markdown solo la parte «estable» (bloques ya cerrados: hasta el último párrafo en blanco que no
 * esté dentro de un bloque de código sin cerrar) y la cola, que aún puede cambiar, se muestra como texto plano escapado.
 * Así no se re-parsea todo el mensaje en cada trozo y no hay saltos de formato (una tabla o lista a medias no parpadea).
 * Puro y probado con node --test.
 */
export function splitStable(text) {
  const s = String(text || '')
  let inFence = false, lastBreak = 0, pos = 0
  for (const line of s.split('\n')) {
    const end = pos + line.length + 1
    if (/^\s*(```|~~~)/.test(line)) inFence = !inFence
    // Un salto de bloque cerrado: línea en blanco fuera de un bloque de código y fuera de una tabla en curso.
    if (!inFence && line.trim() === '' && end <= s.length) lastBreak = end
    pos = end
  }
  return { stable: s.slice(0, lastBreak), tail: s.slice(lastBreak) }
}

export const escapeHtml = (t) => String(t || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')

/**
 * Crea un renderizador con memoria: si la parte estable crece, solo se re-parsea ella (no la cola); si no cambia, se reutiliza el HTML.
 * `render` es el renderizador de Markdown (inyectable para probarlo sin DOM).
 */
export function makeIncremental(render, { hold = () => false } = {}) {
  let lastStable = '', lastHtml = '', blocks = []
  return (text) => {
    const source = String(text || '')
    // A replacement or retry may invalidate even the first block.
    if (!source.startsWith(lastStable)) {
      lastStable = ''
      lastHtml = ''
      blocks = []
    }
    const { stable, tail } = splitStable(source.slice(lastStable.length))
    const result = (rest, held = false) => ({
      blocks, html: lastHtml, tail: rest, tailHtml: escapeHtml(rest).replace(/\n/g, '<br>'), held,
    })
    if (!stable) return result(tail)
    if (blocks.length && hold()) return result(stable + tail, true)
    // Keep a batch together when it arrived in one frame. Preserve object
    // identity for Solid's For, including repeated identical paragraphs.
    const html = render(stable)
    blocks = [...blocks, { html }]
    lastStable += stable
    lastHtml += html
    return result(tail)
  }
}

/**
 * PERF-ARCH 2: conserva la IDENTIDAD de las partes que no cambiaron entre dos fotogramas del streaming. `renderContent` crea objetos
 * nuevos en cada llamada; con `<For>` (clave = referencia) eso reconstruía TODAS las partes (re-parseo completo del Markdown y
 * bloques de código recreados) en cada fotograma. Con identidad estable solo se toca la parte que crece. Puro.
 */
export function reuseParts(prev, next) {
  if (!prev || !prev.length) return next
  return next.map((p, i) => {
    const q = prev[i]
    return q && q.type === p.type && q.lang === p.lang && q.content === p.content ? q : p
  })
}
