/** sources.js — archivos que acompañan a una petición y cambios de todo el proyecto. Sin DOM ni Solid: se prueba con `node --test`. */
export const SOURCES_MAX = 10 * 1024 * 1024
/** Entornos donde cada afirmación puede llevar su cita al lado. */
export const canGround = (type, files) => !!files?.length && ['docs', 'slides', 'sheet'].includes(type)
/** Cambios que se piden de una vez para todo el proyecto. En los demás entornos no hay texto que reescribir. */
export const wholeFor = (type) => (['slides', 'docs', 'design', 'whiteboard'].includes(type) ? ['exec', 'warm', 'lang'] : [])
export const textLength = (files) => files.reduce((n, f) => n + (f.text?.length || 0), 0)
export const dataLength = (files) => files.reduce((n, f) => n + (f.size || 0), 0)
/** «3 pestañas: Ventas, Costes, Notas» o «12 partes». */
export function partsLine(parts, tr) {
  const names = (parts || []).map((p) => (p.ref.includes('!') ? p.ref.split('!').pop() : '')).filter(Boolean)
  return names.length ? names.slice(0, 6).join(', ') + (names.length > 6 ? '…' : '') : tr('gen.src_parts', { n: (parts || []).length })
}
