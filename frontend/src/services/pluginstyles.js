// pluginstyles.js — estilos de salida de plugins (ECO-07): reglas puras, probadas con node --test.
// Un estilo de plugin tiene id `plug-<plugin>-<nombre>`. Solo se puede ELEGIR si el usuario lo aprobó; solo cambia el tono, nunca los permisos.
export const PLUG_RE = /^plug-[a-z0-9][a-z0-9-]{0,74}$/
export const isPluginStyle = (id) => typeof id === 'string' && PLUG_RE.test(id)
// CC-16: estilos en archivo (usuario/proyecto): `file-user-<x>` / `file-project-<x>`; el servidor los valida y, si no valen, no añade nada.
export const FILE_RE = /^file-(user|project)-[a-z0-9][a-z0-9-]{0,40}$/
export const isFileStyle = (id) => typeof id === 'string' && FILE_RE.test(id)

/** Ids aprobados de la lista que devuelve GET /api/plugins/styles. */
export const approvedIds = (styles) => new Set((styles || []).filter(s => s && s.approved).map(s => s.id))

/** Estilos elegibles (aprobados), agrupados por plugin: [{plugin, name, styles:[…]}] en orden estable. */
export function groupByPlugin(styles, onlyApproved = false) {
  const g = new Map()
  for (const s of styles || []) {
    if (!s || (onlyApproved && !s.approved)) continue
    if (!g.has(s.plugin)) g.set(s.plugin, { plugin: s.plugin, name: s.plugin_name || s.plugin, styles: [] })
    g.get(s.plugin).styles.push(s)
  }
  return [...g.values()]
}

/**
 * Id de estilo que se manda al servidor. Un estilo de plugin que ya no está aprobado (o no es un id válido) cae a «normal».
 * `approved` = Set de ids aprobados, o null si la lista aún no se cargó (entonces se manda tal cual: el servidor decide).
 */
export function resolveStyle(id, approved, base) {
  if (!id) return 'normal'
  if (base.includes(id)) return id
  if (isFileStyle(id)) return id
  if (!isPluginStyle(id)) return 'normal'
  return approved && !approved.has(id) ? 'normal' : id
}

/** ¿Se puede aprobar otro estilo? (tope que fija el servidor). */
export const canApproveMore = (styles, max) => (styles || []).filter(s => s.approved).length < (max || 20)
