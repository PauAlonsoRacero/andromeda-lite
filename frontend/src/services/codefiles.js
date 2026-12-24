/** codefiles.js — PANE-04: lógica pura del panel de archivos (rutas, filas visibles del árbol, menú contextual). */
export const joinPath = (dir, name) => (dir ? dir + '/' + name : name)
export const parentOf = (p) => { const i = String(p).lastIndexOf('/'); return i < 0 ? '' : p.slice(0, i) }

/** Filas visibles del árbol a partir de los listados ya cargados y las carpetas abiertas (no recorre lo no cargado). */
export function visibleRows(lists, openDirs, dir = '', depth = 0) {
  const rows = []
  for (const e of (lists[dir] || [])) {
    const path = joinPath(dir, e.name)
    rows.push({ ...e, path, depth, open: e.type === 'dir' && openDirs.has(path) })
    if (e.type === 'dir' && openDirs.has(path) && !e.skipped) rows.push(...visibleRows(lists, openDirs, path, depth + 1))
  }
  return rows
}

/** Acciones del menú contextual según el elemento y lo que el sistema ofrece. «Abrir en VS Code» solo si existe `code`. */
export function menuActions(row, { hasVscode = true } = {}) {
  const acts = [{ id: 'copy_path' }, { id: 'reveal' }]
  if (row?.type === 'file') acts.unshift({ id: 'default' }, ...(hasVscode ? [{ id: 'vscode' }] : []))
  return acts
}
export const OPEN_IN_IDS = new Set(['default', 'reveal', 'vscode'])

// ── UI-B: carpeta de la sesión, vista previa, resaltado, marcas de git, operaciones ──
const IMG = /\.(png|jpe?g|gif|webp|svg|ico|bmp|avif)$/i
const MD = /\.(md|markdown|mdx)$/i
const LANGS = { js: 'js', mjs: 'js', cjs: 'js', jsx: 'js', ts: 'js', tsx: 'js', json: 'json', py: 'py', rb: 'py', sh: 'sh', bash: 'sh', zsh: 'sh',
  css: 'css', scss: 'css', html: 'html', xml: 'html', svg: 'html', go: 'c', rs: 'c', c: 'c', h: 'c', cpp: 'c', java: 'c', kt: 'c', swift: 'c', toml: 'sh', yml: 'sh', yaml: 'sh' }
export const previewKind = (p) => (IMG.test(p) ? 'image' : MD.test(p) ? 'markdown' : langOf(p) ? 'code' : 'text')
export const langOf = (p) => LANGS[String(p).split('.').pop().toLowerCase()] || ''

const KW = {
  js: 'const let var function return if else for while do switch case break continue new class extends import export from default async await try catch finally throw typeof instanceof in of null undefined true false this',
  py: 'def return if elif else for while in not and or import from as class try except finally raise with lambda None True False self pass yield async await',
  c: 'int char void return if else for while switch case break continue struct enum fn let mut pub use impl func package import var const true false nil null class public private static',
  sh: 'if then else fi for do done case esac function export local return in true false',
  css: '', json: 'true false null', html: '',
}
const RX = {
  js: /(\/\/[^\n]*|\/\*[\s\S]*?\*\/)|("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)|(\b\d[\d_.xXa-fA-F]*\b)|([A-Za-z_$][\w$]*)/g,
  py: /(#[^\n]*)|("""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')|(\b\d[\d_.]*\b)|([A-Za-z_]\w*)/g,
  sh: /(#[^\n]*)|("(?:\\.|[^"\\])*"|'[^']*')|(\b\d+\b)|([A-Za-z_][\w-]*)/g,
  c: /(\/\/[^\n]*|\/\*[\s\S]*?\*\/)|("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')|(\b\d[\d_.xXa-fA-F]*\b)|([A-Za-z_]\w*)/g,
  css: /(\/\*[\s\S]*?\*\/)|("[^"\n]*"|'[^'\n]*')|(#[0-9a-fA-F]{3,8}\b|\b\d[\d.]*(?:px|rem|em|%|ms|s|vh|vw)?\b)|([a-z-]+(?=\s*:))/g,
  json: /()("(?:\\.|[^"\\])*")|(-?\b\d[\d.eE+-]*\b)|(\b[a-z]+\b)/g,
  html: /(<!--[\s\S]*?-->)|("[^"]*"|'[^']*')|()(<\/?[A-Za-z][\w-]*|\/?>)/g,
}
/** Resaltado sin HTML: [{t: texto, c: ''|'c'(comentario)|'s'(cadena)|'n'(número)|'k'(palabra clave)|'p'(propiedad/etiqueta)}]. */
export function highlight(src, lang) {
  const s = String(src || '')
  const rx = RX[lang]
  if (!rx || s.length > 200000) return [{ t: s, c: '' }]
  const kw = new Set((KW[lang] || '').split(' ').filter(Boolean))
  const out = []; let last = 0
  rx.lastIndex = 0
  for (let m; (m = rx.exec(s));) {
    if (m[0] === '') { rx.lastIndex++; continue }
    const c = m[1] ? 'c' : m[2] ? 's' : m[3] ? 'n' : m[4] ? (kw.has(m[4]) ? 'k' : (lang === 'css' || lang === 'html') ? 'p' : '') : ''
    if (!c) continue
    if (m.index > last) out.push({ t: s.slice(last, m.index), c: '' })
    out.push({ t: m[0], c }); last = m.index + m[0].length
  }
  if (last < s.length) out.push({ t: s.slice(last), c: '' })
  return out
}

/** Marcas de git: {ruta: 'M'|'A'|'D'|'?'|'R'} y las carpetas que contienen cambios como 'dir'. */
export function gitMarks(files) {
  const m = {}
  for (const f of files || []) {
    const p = String(f.path || '').replace(/\/$/, '').split(' -> ').pop()
    if (!p) continue
    const st = String(f.status || '?').trim()
    m[p] = st.includes('?') ? '?' : st.includes('A') ? 'A' : st.includes('D') ? 'D' : st.includes('R') ? 'R' : 'M'
    for (let d = parentOf(p); d; d = parentOf(d)) if (!m[d]) m[d] = 'dir'
  }
  return m
}

/** Nombre válido para crear/renombrar (sin separadores ni «..»). */
export const validName = (n) => { const s = String(n || '').trim(); return !!s && s.length <= 255 && !/[\\/\0]/.test(s) && s !== '.' && s !== '..' }

/** Acciones de edición del menú (además de abrir/revelar/copiar). Lo sensible no se toca. */
export function editActions(row) {
  if (!row || row.sensitive || row.symlink) return row?.type === 'file' ? [{ id: 'chat' }] : []
  const a = [{ id: 'rename' }, { id: 'delete' }]
  return row.type === 'dir' ? [{ id: 'new_file' }, { id: 'new_folder' }, ...a] : [{ id: 'chat' }, ...a]
}

/** Texto que se añade al compositor al arrastrar/mandar un archivo al chat como contexto. */
export const chatRef = (path) => `@${String(path).includes(' ') ? `"${path}"` : path} `
