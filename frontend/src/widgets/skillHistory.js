/** skillHistory.js — Utilidades puras del historial de versiones de una skill. */
const RE = /^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})-\d{6}$/

/** «20261020T122332-198926» → fecha local legible; si el formato no es el esperado, devuelve el texto tal cual. */
export function versionLabel(v) {
  const m = RE.exec(String(v || ''))
  if (!m) return String(v || '')
  const d = new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6])
  if (Number.isNaN(d.getTime())) return String(v)
  try { return d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) } catch { return String(v) }
}
