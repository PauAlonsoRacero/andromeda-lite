'use strict'
// Qué trozos de código pueden llegar al modelo. Un archivo excluido por `files.exclude` o `.gitignore` NO llega nunca.

function globToRegex(glob, anchored = false) {
  let g = glob.replace(/^\.\//, '').replace(/\\/g, '/')
  let re = ''
  for (let i = 0; i < g.length; i++) {
    const c = g[i]
    if (c === '*') {
      if (g[i + 1] === '*') { re += '.*'; i++; if (g[i + 1] === '/') i++ } else re += '[^/]*'
    } else if (c === '?') re += '[^/]'
    else if (c === '{') {
      const j = g.indexOf('}', i)
      if (j > i) { re += '(?:' + g.slice(i + 1, j).split(',').map(x => x.replace(/[.+^$()|[\]\\]/g, '\\$&').replace(/\*/g, '[^/]*')).join('|') + ')'; i = j } else re += '\\{'
    } else re += c.replace(/[.+^$()|[\]\\}]/g, '\\$&')
  }
  return new RegExp((anchored ? '^' : '^(?:.*/)?') + re + '(?:/.*)?$')
}

/** files.exclude de VS Code: objeto {patrón: true|false|{when}}; solo cuentan los `true`. */
function excludedByFilesExclude(relPath, filesExclude) {
  const p = relPath.replace(/\\/g, '/')
  return Object.entries(filesExclude || {}).some(([pat, on]) => on === true && globToRegex(pat).test(p))
}

/** .gitignore básico: líneas con *, **, ?, directorios con `/` final y negaciones con `!` (la última que coincide manda). */
function ignoredByGitignore(relPath, gitignoreText) {
  const p = relPath.replace(/\\/g, '/')
  let ignored = false
  for (let raw of String(gitignoreText || '').split(/\r?\n/)) {
    const line = raw.trim()
    if (!line || line.startsWith('#')) continue
    const neg = line.startsWith('!')
    let pat = neg ? line.slice(1) : line
    const dirOnly = pat.endsWith('/')
    pat = pat.replace(/\/$/, '')
    const anchored = pat.startsWith('/') || pat.slice(0, -1).includes('/')
    pat = pat.replace(/^\//, '')
    const re = globToRegex(pat, anchored)
    const hit = dirOnly ? p.split('/').slice(0, -1).some((_, i, a) => re.test(a.slice(0, i + 1).join('/'))) : re.test(p)
    if (hit) ignored = !neg
  }
  return ignored
}

// Archivos que casi siempre guardan secretos: no se envían aunque nadie los haya excluido.
const SECRET_FILES = /(^|\/)(\.env(\..*)?|id_(rsa|ed25519|ecdsa)|.*\.(pem|key|p12|pfx)|credentials(\.json)?|\.npmrc|\.pypirc)$/i

/** @returns {{ok:true, prompt:string, truncated:boolean}|{ok:false, reason:string}} */
function buildContext({ relPath, text, question, filesExclude, gitignore, maxChars = 20000, language = '' }) {
  if (!relPath) return { ok: false, reason: 'El documento no está guardado en la carpeta de trabajo.' }
  if (SECRET_FILES.test(relPath.replace(/\\/g, '/'))) return { ok: false, reason: `«${relPath}» parece contener secretos: no se envía.` }
  if (excludedByFilesExclude(relPath, filesExclude)) return { ok: false, reason: `«${relPath}» está excluido por files.exclude: no se envía.` }
  if (ignoredByGitignore(relPath, gitignore)) return { ok: false, reason: `«${relPath}» está en .gitignore: no se envía.` }
  const body = String(text || '')
  if (!body.trim()) return { ok: false, reason: 'No hay texto que enviar.' }
  const cut = body.length > maxChars
  const code = cut ? body.slice(0, maxChars) : body
  const fence = '`'.repeat(Math.max(3, (code.match(/`+/g) || []).reduce((m, s) => Math.max(m, s.length), 0) + 1))
  const prompt = `${String(question || '').trim() || 'Explica este código.'}\n\nArchivo: ${relPath}\n${fence}${language}\n${code}\n${fence}` + (cut ? '\n(El texto se recortó por tamaño.)' : '')
  return { ok: true, prompt, truncated: cut }
}

module.exports = { buildContext, excludedByFilesExclude, ignoredByGitignore, globToRegex, SECRET_FILES }
