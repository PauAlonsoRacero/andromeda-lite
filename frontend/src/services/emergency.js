/** emergency.js — «detener todo» (18.3): llama a /api/emergency/stop y corta también la generación local en curso. */
import { matchEvent } from './keymap.js'

export async function stopEverything(fetchFn = globalThis.fetch) {
  try {
    const r = await fetchFn('/api/emergency/stop', { method: 'POST' })
    const d = await r.json().catch(() => ({}))
    return { ok: !!r.ok && d.ok !== false, jobs: d.jobs_cancelled || 0, mcp: d.mcp_closed || 0 }
  } catch { return { ok: false, jobs: 0, mcp: 0 } }
}
/** Binding canónico (PMN-017): Primary+Mayús+. — ⌘⇧. en macOS, Ctrl+Mayús+. en Windows/Linux. */
export const EMERGENCY_BINDING = 'Primary+Shift+.'
/**
 * ¿Es la tecla de «detener todo»? Sin `platform` se conserva el criterio histórico (Ctrl o Cmd + Mayús + «.»/«>»/Period);
 * con `platform` ('mac'|'windows'|'linux') se aplica Primary estricto (PMN-018). App.jsx usa el registro, no esta función.
 */
export const isEmergencyKey = (e, platform) => platform
  ? matchEvent(e, EMERGENCY_BINDING, platform)
  : !!((e.ctrlKey || e.metaKey) && e.shiftKey && !e.altKey && (e.key === '.' || e.key === '>' || e.code === 'Period'))
