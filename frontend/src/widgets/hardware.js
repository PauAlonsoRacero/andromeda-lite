/**
 * hardware.js — Lógica pura del panel de GPU (MLOps fase 3). Sin DOM.
 * Los umbrales son pautas generales (no del fabricante de TU tarjeta): VRAM ≥ 85 % atención, ≥ 95 % crítico;
 * temperatura ≥ 80 °C atención, ≥ 90 °C crítico. Un dato no disponible (None) NO se pinta como 0 ni como «normal».
 */
export const HW_THRESHOLDS = {
  vram: { warn: 85, bad: 95, dir: 'up' },
  temp: { warn: 80, bad: 90, dir: 'up' },
}

const gb = (mb) => (mb == null ? null : mb / 1024)

/** Tarjetas de la lectura en vivo de una GPU ({mem_used_mb, mem_total_mb, temp_c, power_w, util_pct}). */
export function gpuCards(g) {
  if (!g) return []
  const pct = g.mem_used_mb != null && g.mem_total_mb ? (100 * g.mem_used_mb) / g.mem_total_mb : null
  return [
    { id: 'vram', value: pct, unit: '%', sub: g.mem_used_mb == null ? null : `${gb(g.mem_used_mb).toFixed(1)} / ${gb(g.mem_total_mb).toFixed(1)} GB`, th: HW_THRESHOLDS.vram },
    { id: 'temp', value: g.temp_c, unit: '°C', sub: null, th: HW_THRESHOLDS.temp },
    { id: 'power', value: g.power_w, unit: 'W', sub: null, th: null },
    { id: 'util', value: g.util_pct, unit: '%', sub: null, th: null },
  ]
}

export function formatHw(v, unit) {
  if (v == null || !Number.isFinite(v)) return '—'
  return unit === '%' ? v.toFixed(v < 10 ? 1 : 0) + ' %' : unit === 'W' ? v.toFixed(0) + ' W' : v.toFixed(0) + ' °C'
}

/** Intervalo de refresco: se respeta el mínimo y se alarga si el propio muestreo es caro (≥ 5 % del intervalo). */
export function refreshInterval(sampleMs, base = 10000) {
  const ms = Number.isFinite(sampleMs) ? sampleMs : 0
  return Math.max(base, Math.ceil((ms * 20) / 1000) * 1000)
}
