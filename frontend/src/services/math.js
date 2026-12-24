/**
 * math.js — matemáticas en las respuestas (20.6). KaTeX se carga SOLO si hay fórmulas y nunca toca la lista cerrada de DOMPurify:
 *  1) antes de Markdown, las fórmulas se sustituyen por marcadores (fuera de bloques/código en línea);
 *  2) tras sanear, el marcador se cambia por <span class="math-i|math-d">tex escapado</span> (HTML nuestro, no del modelo);
 *  3) en el DOM, `typesetMath` importa KaTeX y renderiza cada span con trust:false. Si falla, queda el TeX como texto.
 * Detecta $$…$$, \[…\], \(…\) y $…$ (este último con reglas contra el dinero: «$5 y $10» no es una fórmula). Puro y probado.
 */
const A = '', B = ''

export const escapeHtml = (t) => String(t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')

/** ¿El contenido de $…$ parece una fórmula y no dinero/prosa? */
export function pareceFormula(s) {
  if (!s || s !== s.trim() || s.length > 400 || s.includes('\n\n')) return false
  if (/^[\d.,\s]+$/.test(s)) return false                       // «$5$», «$10,50$»
  return /[\\^_={}+\-*/<>|]|[a-zA-Z]/.test(s)
}

/** Sustituye fórmulas por marcadores. Devuelve { text, items:[{tex, display}] }. No toca código (``` ``` ni `…`). */
export function protegerMatematicas(src) {
  const text = String(src || '')
  if (!/[$\\]/.test(text)) return { text, items: [] }
  const items = []
  const put = (tex, display) => { items.push({ tex, display }); return `${A}${items.length - 1}${B}` }
  // Se trocea por bloques de código para no tocarlos
  const partes = text.split(/(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`)/g)
  const out = partes.map((p, i) => {
    if (i % 2 === 1) return p
    return p
      .replace(/\$\$([\s\S]+?)\$\$/g, (m, t) => (t.trim() && t.length < 2000 ? put(t.trim(), true) : m))
      .replace(/\\\[([\s\S]+?)\\\]/g, (m, t) => (t.trim() && t.length < 2000 ? put(t.trim(), true) : m))
      .replace(/\\\(([\s\S]+?)\\\)/g, (m, t) => (t.trim() && t.length < 400 ? put(t.trim(), false) : m))
      .replace(/(?<![\\$\w])\$(?!\s)([^$\n]+?)(?<!\s)\$(?![\d$\w])/g, (m, t) => (pareceFormula(t) ? put(t, false) : m))
  })
  return { text: out.join(''), items }
}

/** Tras sanear: cambia los marcadores por spans con el TeX escapado. */
export function restaurarMatematicas(html, items) {
  if (!items?.length) return html
  return html.replace(new RegExp(`${A}(\\d+)${B}`, 'g'), (m, n) => {
    const it = items[+n]
    return it ? `<span class="${it.display ? 'math-d' : 'math-i'}">${escapeHtml(it.tex)}</span>` : ''
  })
}

let _katex = null
export const resetKatex = () => { _katex = null }      // solo para pruebas
const OPCIONES = { throwOnError: false, trust: false, strict: 'ignore', maxSize: 20, maxExpand: 1000, output: 'htmlAndMathml', errorColor: '#cc4444' }

/** Renderiza las fórmulas pendientes de `root`. Sin fórmulas no importa nada (cero coste). */
export async function typesetMath(root, loader = async () => { await import('katex/dist/katex.min.css'); return (await import('katex')).default }) {
  const pend = root?.querySelectorAll ? [...root.querySelectorAll('.math-i:not([data-ok]), .math-d:not([data-ok])')] : []
  if (!pend.length) return 0
  try { _katex = _katex || await loader() } catch { return 0 }          // sin KaTeX: se queda el TeX como texto
  let n = 0
  for (const el of pend) {
    const tex = el.textContent || ''
    try { _katex.render(tex, el, { ...OPCIONES, displayMode: el.classList.contains('math-d') }); el.setAttribute('data-ok', '1'); n++ } catch { el.setAttribute('data-ok', '0'); el.textContent = tex }
  }
  return n
}
