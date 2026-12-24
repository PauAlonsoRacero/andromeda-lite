// provenance.js — ART2-024: etiquetas de procedencia, estado y antigüedad por widget (puro; los datos vienen de GET /api/art2/{id}/data/status).
export const STATE_KEYS = { ok: 'data.state_ok', stale: 'data.state_stale', error: 'data.state_error', never: 'data.state_never' }

/** «hace 5 min», «hace 3 h», «hace 2 d» (null → «sin actualizar»). Sin Intl para ser determinista. */
export function ageLabel(seconds) {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return 'sin actualizar'
  if (seconds < 60) return 'hace instantes'
  if (seconds < 3600) return `hace ${Math.floor(seconds / 60)} min`
  if (seconds < 86400) return `hace ${Math.floor(seconds / 3600)} h`
  return `hace ${Math.floor(seconds / 86400)} d`
}

/** Fila lista para pintar. Los datos antiguos o sin calcular se marcan (`warn`); un error nunca se oculta. */
export function widgetBadge(w) {
  const state = STATE_KEYS[w && w.state] ? w.state : 'never'
  return { id: w && w.id, state, warn: state !== 'ok', age: ageLabel(w ? w.age_seconds : null), query: String((w && w.query) || ''),
           source: `${w && w.source_kind === 'mcp' ? 'MCP' : 'archivo'}: ${String((w && w.source) || '')}`, error: w && w.error ? String(w.error).slice(0, 240) : '' }
}

export const panelWarnings = (status) => ((status && status.widgets) || []).filter((w) => w.state !== 'ok').length
