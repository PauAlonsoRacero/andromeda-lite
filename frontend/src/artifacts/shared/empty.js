/** empty.js — ¿hay algo hecho ya en el artefacto? Mientras no, el entorno enseña sus muestras. */
const text = (v) => typeof v === 'string' && v.trim() !== ''
export function isEmpty(type, c) {
  if (!c) return true
  if (type === 'docs') return !(c.blocks || []).some((b) => !['paragraph', 'heading'].includes(b.type) || text(b.text))
  if (type === 'slides') return !(c.slides || []).length
  if (type === 'design') return !(c.artboards || []).length
  if (type === 'whiteboard') return !(c.nodes || []).length
  if (type === 'page') return !text(c.html)
  if (type === 'data') return !(c.widgets || []).length
  if (type === 'sheet') return (c.sheets || [c]).every((s) => (s.rows || []).every((r) => r.every((x) => x === null || x === undefined || x === '')))
  return false
}
