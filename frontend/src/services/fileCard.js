/**
 * fileCard.js — UI7-FILE (19-dic). Tarjeta «archivo creado» en el chat, como la de Claude («Informe gamepulse · Documento · PDF»),
 * con una portada real del archivo antes de abrirlo. Decide cómo pintar la portada según el tipo. Puro (node --test).
 */
const q = encodeURIComponent
export const extOf = (p) => { const n = String(p || '').split(/[\\/]/).pop() || ''; const i = n.lastIndexOf('.'); return i > 0 ? n.slice(i + 1).toLowerCase() : '' }

/** «informe_gamepulse-v2.pdf» → «Informe gamepulse v2» */
export function titleOf(path) {
  const n = String(path || '').split(/[\\/]/).pop() || ''
  const base = n.includes('.') ? n.slice(0, n.lastIndexOf('.')) : n
  const s = base.replace(/[_-]+/g, ' ').replace(/\s+/g, ' ').trim()
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : n
}

const KIND = {
  pdf: 'doc', docx: 'doc', doc: 'doc', odt: 'doc', md: 'doc', txt: 'doc', rtf: 'doc',
  pptx: 'slides', key: 'slides', odp: 'slides',
  xlsx: 'sheet', xls: 'sheet', csv: 'sheet', ods: 'sheet',
  html: 'web', htm: 'web',
  png: 'image', jpg: 'image', jpeg: 'image', gif: 'image', webp: 'image', svg: 'image',
  py: 'code', js: 'code', jsx: 'code', ts: 'code', tsx: 'code', json: 'code', css: 'code', sh: 'code', sql: 'code', yaml: 'code', yml: 'code', xml: 'code',
}
export const kindOf = (p) => KIND[extOf(p)] || 'file'

/** Clave i18n del tipo («Documento», «Presentación»…) */
export const kindKey = (p) => 'ui7.fk_' + kindOf(p)

/** Carpeta de la que sale el archivo, como parámetros: la de Code o la del proyecto; sin nada, la de trabajo. */
export const placeQuery = (o) => (o.folder ? `&folder=${q(o.folder)}` : o.project ? `&project=${q(o.project)}` : '')

/** Dirección para VERLO por su ruta real (así el CSS y las imágenes relativas de una página se resuelven). */
export function viewUrl(o, { scripts = false, v = 0 } = {}) {
  if (extOf(o.path) === 'pptx') return `/api/files/preview?path=${q(o.path)}${placeQuery(o)}`
  const base = o.folder ? `/api/code/folders/${q(o.folder)}/fs/view` : o.project ? `/api/projects/${q(o.project)}/view` : '/api/files/view'
  const query = [v ? `v=${v}` : '', scripts ? 'scripts=1' : ''].filter(Boolean).join('&')
  return `${base}/${String(o.path || '').split('/').map(q).join('/')}${query ? '?' + query : ''}`
}

/** Las que se enseñan de entrada y las que quedan tras «Ver N más»: primero lo que se abre tal cual; el código, detrás. */
export function headCards(files, max = 4) {
  const list = files || []
  if (list.length <= max) return { head: list, rest: [] }
  const rank = (f) => (f.artifact || ['doc', 'slides', 'sheet', 'web', 'image'].includes(kindOf(f.path)) ? 0 : 1)
  const sorted = [...list].sort((a, b) => rank(a) - rank(b))
  return { head: sorted.slice(0, max), rest: sorted.slice(max) }
}

/** Cómo se dibuja la portada: imagen, documento renderizado (iframe sin scripts), web (iframe sin scripts) o primeras líneas. */
export function coverPlan(o) {
  if (o.artifact) return { how: 'icon', portrait: false }
  const e = extOf(o.path), proj = placeQuery(o)
  const raw = `/api/files/raw?path=${q(o.path)}${proj}`
  if (['png', 'jpg', 'jpeg', 'gif', 'webp', 'svg'].includes(e)) return { how: 'img', src: raw }
  if (['pdf', 'docx', 'pptx', 'xlsx'].includes(e)) return { how: 'frame', src: `/api/files/preview?path=${q(o.path)}${proj}`, portrait: e !== 'pptx' && e !== 'xlsx' }
  if (['html', 'htm'].includes(e)) return { how: 'frame', src: viewUrl(o), portrait: false }
  if (['md', 'txt', 'csv', 'json', 'py', 'js', 'jsx', 'ts', 'css', 'sql', 'yaml', 'yml', 'sh', 'xml'].includes(e)) return { how: 'text', src: raw, portrait: true }
  return { how: 'icon', portrait: true }
}

/** Primeras líneas legibles para la portada de texto. */
export function excerpt(text, ext) {
  let s = String(text || '')
  if (ext === 'md') s = s.replace(/^#+\s*/gm, '').replace(/[*_`>]/g, '')
  return s.split('\n').map(l => l.trimEnd()).filter((l, i, a) => l || (a[i - 1] && a[i - 1].trim())).slice(0, 14).join('\n').slice(0, 600)
}

export const sizeLabel = (n) => (!n ? '' : n < 1024 ? `${n} B` : n < 1048576 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1048576).toFixed(1)} MB`)
