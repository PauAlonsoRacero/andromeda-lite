// ccSecurityView.js — C1: modelos de vista PUROS para /hooks (CC-02) y la precedencia de configuración (CC-31). Solo lectura.
export function scopeLabel(s) {
  return ({ managed: 'Administrador', usuario: 'Usuario', proyecto: 'Proyecto', defecto: 'Por defecto' })[s] || String(s || '—')
}

export function showValue(v) {
  if (v === null || v === undefined) return '—'
  if (Array.isArray(v)) return v.length ? v.join(', ') : '(vacío)'
  if (typeof v === 'object') return JSON.stringify(v)
  return String(v)
}

/** Filas de «qué valor rige y por qué», con los avisos de lo ignorado del proyecto. */
export function precedenceRows(data) {
  const rows = (data?.rows || []).map((r) => ({
    key: r.key, value: showValue(r.value), scope: scopeLabel(r.scope), why: r.why || '', locked: !!r.locked,
    ignored: (r.overridden || []).map((o) => `${scopeLabel(o.scope)}: ${showValue(o.value)} (no rige)`),
  }))
  const avisos = [...(data?.warnings || []).map((w) => w.text), ...(data?.project_findings || []).map((f) => `${f.file}: ${f.why}`)]
  return { rows, warnings: [...new Set(avisos)] }
}

export function matrixRows(data) {
  return (data?.matrix || []).map((m) => ({ key: m.key, managed: m.managed, usuario: m.usuario, proyecto: m.proyecto, sensitive: !!m.sensitive }))
}

/** Hooks internos y de usuario en una sola lista de solo lectura; el contrato se enseña, no se edita. */
export function hooksRows(data) {
  const internos = (data?.internal || []).map((h) => ({ origin: 'interno', event: h.event, name: h.name, kind: h.kind, filter: h.if || '', onFailure: h.on_failure }))
  const usuario = (data?.user || []).map((h) => ({
    origin: 'usuario', event: h.event, name: h.label, kind: h.security ? 'security' : 'usuario', filter: h.if || h.match || '', onFailure: h.security ? 'block' : h.on_failure,
  }))
  return [...internos, ...usuario]
}

export function eventMapRows(data) {
  return (data?.events || []).map((e) => ({ cc: e.claude_code, interno: e.interno || '—', usuario: e.usuario || '—', estado: e.estado }))
}
