/**
 * tables.js — Tablas de las respuestas (Fase 20.2): reparación de tablas mal formadas (solo para MOSTRAR) y exportación.
 * Todo es puro (texto ↔ filas) salvo `tableToRows`, que lee un <table> ya saneado.
 */

const SEP = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/
const isRow = (l) => { const s = l.trim(); return s.length > 2 && s.startsWith('|') && s.endsWith('|') && s.indexOf('|', 1) > 0 && s.indexOf('|', 1) < s.length - 1 || /^\s*\|.*\|.*\|\s*$/.test(l) }
const cols = (l) => l.trim().replace(/^\||\|$/g, '').split('|').length

/**
 * Repara los fallos típicos de los modelos pequeños sin tocar el texto guardado:
 *  · falta la línea separadora `|---|---|` tras la cabecera → se añade con el mismo nº de columnas;
 *  · la tabla pega con el párrafo anterior (sin línea en blanco) → se inserta la línea en blanco.
 * No toca nada dentro de bloques de código. Si la tabla ya es válida, devuelve el texto idéntico.
 */
export function repairTables(md) {
  if (!md || md.indexOf('|') < 0) return md || ''
  const lines = md.split('\n'), out = []
  let fence = false
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i]
    if (/^\s*(```|~~~)/.test(l)) { fence = !fence; out.push(l); continue }
    if (fence || !isRow(l) || SEP.test(l)) { out.push(l); continue }
    const prev = out.length ? out[out.length - 1] : ''
    const startsGroup = !isRow(prev) && !SEP.test(prev)
    if (!startsGroup) { out.push(l); continue }
    const next = lines[i + 1]
    if (next === undefined || !isRow(next)) { out.push(l); continue }            // una sola línea con barras: no es una tabla
    if (prev.trim() !== '' && !/^\s*([-*+]|\d+[.)])\s/.test(prev) && !/^\s*>/.test(prev)) out.push('')
    out.push(l)
    if (!SEP.test(next)) out.push('|' + Array(cols(l)).fill(' --- ').join('|') + '|')
  }
  return out.join('\n')
}

/** Filas de texto de un <table> (cabecera incluida). */
export function tableToRows(table) {
  return [...table.querySelectorAll('tr')].map(tr => [...tr.children].map(c => (c.textContent || '').replace(/\s+/g, ' ').trim()))
}

export function toMarkdown(rows) {
  if (!rows.length) return ''
  const n = Math.max(...rows.map(r => r.length))
  const pad = (r) => Array.from({ length: n }, (_, i) => String(r[i] ?? '').replace(/\|/g, '\\|'))
  const line = (r) => '| ' + pad(r).join(' | ') + ' |'
  return [line(rows[0]), '| ' + Array(n).fill('---').join(' | ') + ' |', ...rows.slice(1).map(line)].join('\n')
}

/** Pega bien en Excel / Numbers / Hojas de cálculo. */
export function toTSV(rows) { return rows.map(r => r.map(c => String(c).replace(/[\t\r\n]+/g, ' ')).join('\t')).join('\n') }

/** Evita la inyección de fórmulas al abrir el CSV en una hoja de cálculo: ='…' + @ al principio se neutralizan (números negativos no). */
export function csvCell(v) {
  let s = String(v ?? '')
  if (/^[=+@]/.test(s) || (/^-/.test(s) && !/^-?\d+([.,]\d+)?$/.test(s))) s = "'" + s
  return /[",\n\r;]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s
}
export function toCSV(rows) { return rows.map(r => r.map(csvCell).join(',')).join('\r\n') }
