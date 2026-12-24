/**
 * artifactfw.js — Marco de artefactos (ART-01..06) en el cliente.
 *
 * Lo que vive aquí es puro (sin DOM): el esquema de mensajes postMessage entre el panel y el iframe
 * aislado de un diseño, la URL del visor y los parches que produce cada editor. El contenido del
 * iframe NO es fiable: solo se aceptan mensajes con forma conocida, de ese iframe, con tamaños acotados.
 */
export const TYPES = ['docs', 'slides', 'design', 'data', 'whiteboard', 'sheet', 'page']   // la lista con metadatos está en artifacts/registry.js (UX-011)
export const FRAME_SANDBOX = 'allow-scripts'          // sin allow-same-origin: el iframe no toca el panel, las cookies ni /api
export const MSG_LIMITS = { path: 40, depth: 24, text: 20000, batch: 50 }

const esEntero = (n) => Number.isInteger(n) && n >= 0 && n < 1e6

/** Valida un mensaje del iframe de diseño. Devuelve el mensaje normalizado o null (se descarta en silencio). */
export function validarMensaje(m) {
  if (!m || typeof m !== 'object' || Array.isArray(m) || m.andromeda !== 'design') return null
  if (m.type === 'ready') return { type: 'ready' }
  if (m.type === 'select') {
    if (!Array.isArray(m.path) || m.path.length > MSG_LIMITS.depth || !m.path.every(esEntero)) return null
    return { type: 'select', path: m.path.slice(), tag: String(m.tag || '').slice(0, 20).toLowerCase(), text: String(m.text || '').slice(0, 200) }
  }
  return null
}

/** URL del visor aislado de un artboard (la página y su CSP las sirve el backend; el contenido no es fiable). */
export const frameUrl = (id, board, rev) => `/api/art/${encodeURIComponent(id)}/frame/${encodeURIComponent(board)}?r=${Number(rev) || 0}`

/** Parche para editar un elemento de un diseño (el servidor revalida y rechaza lo no permitido). */
export const opEditarElemento = (artboard, path, { text, style } = {}) => ({ op: 'edit_element', artboard, path, changes: { ...(text !== undefined ? { text } : {}), ...(style !== undefined ? { style } : {}) } })
export const opToken = (name, value) => ({ op: 'set', path: `/tokens/${name}`, value })
export const opTitulo = (i, text) => ({ op: 'set', path: `/slides/${i}/title`, value: String(text).slice(0, 200) })
export const opMoverDiapositiva = (from, to) => ({ op: 'move_slide', from, to })
export const opNodo = (i, x, y) => [{ op: 'set', path: `/nodes/${i}/x`, value: Math.round(x) }, { op: 'set', path: `/nodes/${i}/y`, value: Math.round(y) }]

/** Resumen legible de una diapositiva para la miniatura. */
export function miniatura(s) {
  const t = String(s?.title || s?.heading || '').slice(0, 60)
  const n = Array.isArray(s?.bullets) ? s.bullets.length : Array.isArray(s?.items) ? s.items.length : 0
  return { title: t || '—', lines: n, layout: s?.layout || 'content' }
}

/** Llamadas a la API con control de revisión. 409 → { conflict } para que la UI ofrezca elegir. */
export async function api(path, opts = {}) {
  const r = await fetch(`/api/art${path}`, opts.body !== undefined ? { method: opts.method || 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(opts.body) } : { method: opts.method || 'GET' })
  const d = await r.json().catch(() => ({}))
  if (r.status === 409) return { conflict: d }
  if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`)
  return d
}
export const parchar = (id, base, ops, opts = {}) => api(`/${id}/patch`, { body: { base_revision: base, ops, ...(opts.actor ? { actor: opts.actor } : {}), ...(opts.coalesce ? { coalesce: true } : {}) } })

/** Cola de escrituras del artefacto abierto: dos ediciones seguidas salían a la vez con la misma revisión y la segunda chocaba con la primera. */
export function createQueue() {
  let last = Promise.resolve()
  return {
    run(fn) { const r = last.then(fn); last = r.catch(() => {}); return r },
    idle: () => last,
  }
}

const SOLO_VALOR = new Set(['set', 'cell_set', 'set_cell', 'set_formula', 'update_block', 'update_slide', 'set_notes', 'update_node', 'update_style'])
/** ¿Solo pone valores (no mueve índices)? */
export const soloValores = (ops) => Array.isArray(ops) && ops.every((o) => SOLO_VALOR.has(o?.op))
/**
 * Revisión base de un parche que esperó en la cola. `propias` = Map(revisión → ¿solo valores?) de lo que guardó esta vista.
 * Si desde que se escribió solo hubo cambios propios que no movían nada, va sobre la última; si no, sobre la que vio la persona
 * y el servidor rebasa o avisa del conflicto: nunca se escribe en un índice que ya es otra cosa.
 */
export function baseFor(vista, actual, propias) {
  for (let r = vista + 1; r <= actual; r++) if (propias.get(r) !== true) return vista
  return actual
}
