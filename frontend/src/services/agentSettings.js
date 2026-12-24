/** agentSettings.js — equipo de agentes de Code (lógica pura): papeles con modelo propio y lo que espera el visto bueno de la persona. */
export const ROLES = ['plan', 'explore', 'execute', 'review']

/** Modelos que puede usar un papel. El que ya no está instalado sigue a la vista, para que se note que hay que cambiarlo. */
export function roleOptions(cfg, role, same) {
  const now = cfg?.models?.[role] || ''
  const names = [...new Set([...(cfg?.available || []), ...(now ? [now] : [])])]
  return [{ id: '', label: same }, ...names.map(m => ({ id: m, label: m }))]
}

function reason(why, tx) {
  const [kind, ...rest] = String(why).split(':')
  return tx(`pmn.ag_why_${kind}`).replace('{x}', rest.join(':'))
}

/** Agentes y archivos de ajustes del proyecto pendientes → [{ id, title, detail, changed, url, body }] */
export function approvals(team, layers, tx) {
  const agents = (team?.agents || []).filter(a => a.state === 'pending').map(a => ({
    id: a.name, title: a.name, changed: !!a.changed, detail: (a.reasons || []).map(r => reason(r, tx)).join(', '),
    url: `/agents/${encodeURIComponent(a.name)}/approve`, body: { sha256: a.sha256 } }))
  const files = (layers?.pending || []).map(p => ({
    id: p.file, title: tx('pmn.ag_settings').replace('{f}', p.file), changed: !!p.changed, detail: (p.keys || []).map(k => settingValue(p, k)).join(', '),
    url: '/settings/approve', body: { file: p.file, sha256: p.sha256 } }))
  return [...agents, ...files]
}

/** Lo que amplía un archivo de ajustes, con su valor: aprobar a ciegas una clave no dice nada. */
function settingValue(p, key) {
  const v = p.values?.[key]
  return v === undefined ? key : `${key}: ${Array.isArray(v) ? v.join(' · ') : v}`
}
