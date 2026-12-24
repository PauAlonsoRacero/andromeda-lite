// services/powerlevels.js — UX-012: lógica pura de «Configuración de LLM» (sin Solid; se prueba con node --test).

export const LEVELS = ['low', 'mid', 'high', 'ultra']

// Clave i18n del motivo de rechazo que devuelve la API (422 `reason`).
export function reasonKey(reason) {
  const r = String(reason || '')
  if (r === 'tier') return 'ux.power.r_tier'
  if (r === 'memory') return 'ux.power.r_memory'
  if (r === 'not_installed') return 'ux.power.r_not_installed'
  if (r.startsWith('capability:')) return 'ux.power.r_capability'
  return 'ux.power.r_other'
}

// Opciones del selector de un nivel: «Automático» + solo los candidatos que el tier permite (UX-012 regla 3).
export function optionsFor(level) {
  const l = level || {}
  const c = (l.candidates || []).map(m => ({ value: m.model, tier: m.tier, label: `${m.model} · T${m.tier}` }))
  if (l.model && !c.some(o => o.value === l.model)) c.unshift({ value: l.model, tier: null, label: l.model, current: true })
  return [{ value: '', label: null, auto: true }, ...c]
}

export function tiersText(allowed) {
  return (allowed || []).map(n => `T${n}`).join('–')
}
