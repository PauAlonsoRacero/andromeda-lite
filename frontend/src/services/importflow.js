/** importflow.js — ECO-06: lógica pura del asistente de importación (pasos, agrupación, cuerpo del POST). */
export const STEPS = ['origin', 'review', 'confirm', 'done']
export const STATUS_ORDER = ['safe', 'disabled', 'quarantine', 'omitted']
export const KIND_KEY = {
  skill: 'imp.k_skill', agent: 'imp.k_agent', command: 'imp.k_command', style: 'imp.k_style', script: 'imp.k_script',
  hook: 'imp.k_hook', mcp: 'imp.k_mcp', session: 'imp.k_session', instructions: 'imp.k_instructions',
}
export const statusKey = (s) => 'imp.st_' + (STATUS_ORDER.includes(s) ? s : 'omitted')
export const kindKey = (k) => KIND_KEY[k] || 'imp.k_other'

/** Elementos agrupados por estado, siempre con las cuatro claves. */
export function groupByStatus(items) {
  const g = { safe: [], disabled: [], quarantine: [], omitted: [] }
  for (const it of items || []) (g[it.status] || g.omitted).push(it)
  return g
}
/** Lo que NO queda activo tras importar: se muestra siempre (apagado, en cuarentena u omitido). */
export const offItems = (items) => (items || []).filter((i) => i.status !== 'safe')
/** Se puede importar si hay algo que copiar (seguro o apagado). La cuarentena y lo omitido nunca se copian. */
export const canImport = (rep) => !!rep && ((rep.counts?.safe || 0) + (rep.counts?.disabled || 0)) > 0
export const nextStep = (s) => STEPS[Math.min(STEPS.indexOf(s) + 1, STEPS.length - 1)]
export const prevStep = (s) => STEPS[Math.max(STEPS.indexOf(s) - 1, 0)]
/** Cuerpo de POST /api/imports/apply: siempre con la huella revisada y confirmación expresa. */
export function applyBody(origin, rep, activate) {
  return { ...(origin.zipId ? { zip_id: origin.zipId } : { path: origin.path }), fingerprint: rep.fingerprint, confirm: true, activate: !!activate }
}
export function toBase64(buf) {
  let s = ''
  const u = new Uint8Array(buf)
  for (let i = 0; i < u.length; i += 0x8000) s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000))
  return btoa(s)
}
