// installed.js — AD4 IN-07: lógica pura y llamadas de la pantalla «Instalado» (tokens siempre activos, último uso, desactivar).
// Todo lo que muestra viene medido por el backend (`/api/installed`); aquí solo se ordena, filtra y da formato. Nada se inventa:
// sin datos de uso, «último uso» es desconocido y nunca se marca «sin uso».
import axios from 'axios'

const DAY = 86400

/** «hace N días» a partir de un epoch en segundos; null si no hay dato. */
export function daysAgo(epoch, now = Date.now() / 1000) {
  if (!(epoch > 0)) return null
  return Math.max(0, Math.round(((now - epoch) / DAY) * 10) / 10)
}

/** Estado de uso de una fila: 'unknown' (sin datos de uso), 'never', 'unused' (≥ umbral) o 'recent'. */
export function usageState(row, days = 30) {
  if (!row?.usage_known) return 'unknown'
  if (row.last_used == null) return row.unused ? 'unused' : 'never'
  return (row.days_since_use ?? 0) >= days ? 'unused' : 'recent'
}

/** Ordena por coste siempre activo (desc) y luego por id; con `onlyUnused` deja las candidatas a retirar. */
export function viewRows(report, { onlyUnused = false, onlyEnabled = false } = {}) {
  const rows = [...(report?.plugins || [])]
  const out = rows.filter((r) => (!onlyEnabled || r.enabled) && (!onlyUnused || usageState(r, report?.unused_days) === 'unused'))
  return out.sort((a, b) => (b.tokens_always - a.tokens_always) || String(a.id).localeCompare(String(b.id)))
}

/** Tokens que se liberarían desactivando las filas dadas (solo las activas). */
export function savings(rows) {
  return rows.filter((r) => r.enabled).reduce((n, r) => n + (r.tokens_always || 0), 0)
}

export const fmtTokens = (n) => (n == null ? '—' : n >= 10000 ? `${(n / 1000).toFixed(1)}k` : String(n))

export async function fetchInstalled() {
  try { return (await axios.get('/api/installed')).data } catch { return null }
}
export async function verifyReduction(id) {
  try { return (await axios.get(`/api/installed/${encodeURIComponent(id)}/verify`)).data } catch { return null }
}
export async function uninstallPlan(id, keepData = false) {
  try { return (await axios.get(`/api/installed/${encodeURIComponent(id)}/uninstall-plan`, { params: { keep_data: keepData } })).data } catch { return null }
}
/** Desactivar/activar usa la ruta existente de plugins; el servidor decide (409, cuarentena…). */
export async function setEnabled(id, enabled) {
  try { await axios.post(`/api/plugins/${encodeURIComponent(id)}`, { enabled }); return true } catch { return false }
}
