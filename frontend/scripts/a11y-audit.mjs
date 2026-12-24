// F52 — auditoría estática: botones de solo icono sin nombre accesible. Uso: node scripts/a11y-audit.mjs [--json]
// Un <button> pasa si tiene aria-label/aria-labelledby/title, o si su contenido incluye texto o una expresión {t(...)}.
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

export function auditSource(src, file = '') {
  const out = []
  const re = /<button\b/g
  let m
  while ((m = re.exec(src))) {
    let i = m.index + 7, depth = 0, quote = null
    for (; i < src.length; i++) {                         // fin de la etiqueta de apertura (ignora > dentro de {…} y comillas)
      const c = src[i]
      if (quote) { if (c === quote && src[i - 1] !== '\\') quote = null; continue }
      if (c === '"' || c === "'" || c === '`') { quote = c; continue }
      if (c === '{') depth++
      else if (c === '}') depth--
      else if (c === '>' && depth === 0 && src[i - 1] !== '=') break
    }
    const attrs = src.slice(m.index + 7, i)
    const end = src.indexOf('</button>', i)
    if (end < 0) continue
    if (/\baria-label(ledby)?\s*=/.test(attrs) || /\btitle\s*=/.test(attrs) || /\{\.\.\.props\}/.test(attrs)) continue
    const inner = src.slice(i + 1, end)
    const sinTags = inner.replace(/<svg[\s\S]*?<\/svg>/g, ' ').replace(/<[A-Z][\w.]*[^>]*\/>/g, ' ').replace(/<[^>]+>/g, ' ')
    const hayTexto = /\{\s*t\(|\{\s*[A-Za-z_][\w.]*\s*\}|[A-Za-zÁ-ú]{2,}/.test(sinTags.replace(/\{\s*props\.children\s*\}/g, ' '))   // {m}, {c}… también son texto visible
    if (hayTexto) continue
    const line = src.slice(0, m.index).split('\n').length
    out.push({ file, line, snippet: inner.trim().replace(/\s+/g, ' ').slice(0, 60) })
  }
  return out
}

function walk(d) {
  return readdirSync(d, { withFileTypes: true }).flatMap(e => e.isDirectory() ? walk(join(d, e.name)) : e.name.endsWith('.jsx') ? [join(d, e.name)] : [])
}

if (process.argv[1] && process.argv[1].endsWith('a11y-audit.mjs')) {
  const found = walk('src').flatMap(f => auditSource(readFileSync(f, 'utf8'), f))
  if (process.argv.includes('--json')) console.log(JSON.stringify(found, null, 1))
  else { for (const f of found) console.log(`${f.file}:${f.line}  ${f.snippet}`); console.log(`\n${found.length} botones sin nombre accesible`) }
  process.exit(found.length ? 1 : 0)
}
