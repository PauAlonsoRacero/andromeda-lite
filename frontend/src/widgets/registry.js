/**
 * registry.js — Registro de widgets de MLOps (1.3).
 * Un widget = una métrica de /api/metrics/query + un gráfico.
 * Añadir un gráfico nuevo es añadir una entrada aquí: no hay que tocar el panel.
 *
 *  {id, title, metrics[], chart, size, thresholds?, minEdition}
 *   chart: 'kpi' (cifra + sparkline) | 'line' | 'stacked'
 *   thresholds: {warn, bad, dir:'up'|'down'}  dir 'up' = valores altos son malos
 */
export const RANGES = ['24h', '7d', '30d']

export const WIDGETS = [
  { id: 'latency_p95', title: 'Latencia p95', metrics: ['latency_p95'], chart: 'line', size: 'm', minEdition: 'lite',
    thresholds: { warn: 20000, bad: 60000, dir: 'up' } },
  { id: 'latency_p50', title: 'Latencia p50', metrics: ['latency_p50'], chart: 'kpi', size: 's', minEdition: 'lite' },
  { id: 'tok_per_s', title: 'Velocidad', metrics: ['tok_per_s'], chart: 'line', size: 'm', minEdition: 'lite',
    thresholds: { warn: 8, bad: 3, dir: 'down' } },
  { id: 'ttft_p95', title: 'Primer token p95', metrics: ['ttft_p95'], chart: 'line', size: 'm', minEdition: 'lite',
    thresholds: { warn: 5000, bad: 15000, dir: 'up' } },
  { id: 'tokens', title: 'Tokens: entrada y salida', metrics: ['tokens_in', 'tokens_out'], chart: 'stacked', size: 'l', minEdition: 'lite' },
  { id: 'context_fill', title: 'Contexto usado', metrics: ['context_fill'], chart: 'line', size: 'm', minEdition: 'lite',
    thresholds: { warn: 75, bad: 92, dir: 'up' } },
  { id: 'truncations', title: 'Posibles truncados', metrics: ['truncations'], chart: 'kpi', size: 's', minEdition: 'lite',
    thresholds: { warn: 1, bad: 5, dir: 'up' } },
  { id: 'model_loads', title: 'Cargas del modelo', metrics: ['model_loads'], chart: 'kpi', size: 's', minEdition: 'lite',
    thresholds: { warn: 5, bad: 20, dir: 'up' } },
  { id: 'requests', title: 'Peticiones', metrics: ['requests'], chart: 'kpi', size: 's', minEdition: 'lite' },
  { id: 'error_rate', title: 'Tasa de error', metrics: ['error_rate'], chart: 'kpi', size: 's', minEdition: 'lite',
    thresholds: { warn: 2, bad: 10, dir: 'up' } },
  { id: 'vram_used_pct', title: 'VRAM usada', metrics: ['vram_used_pct'], chart: 'line', size: 'm', minEdition: 'lite',
    thresholds: { warn: 85, bad: 95, dir: 'up' } },
  { id: 'gpu_temp_c', title: 'Temperatura', metrics: ['gpu_temp_c'], chart: 'line', size: 'm', minEdition: 'lite',
    thresholds: { warn: 80, bad: 90, dir: 'up' } },
  { id: 'gpu_power_w', title: 'Potencia', metrics: ['gpu_power_w'], chart: 'line', size: 'm', minEdition: 'lite' },
  { id: 'gpu_util_pct', title: 'Uso de la GPU', metrics: ['gpu_util_pct'], chart: 'kpi', size: 's', minEdition: 'lite' },
  { id: 'degraded_rate', title: 'Respuestas degradadas', metrics: ['degraded_rate'], chart: 'kpi', size: 's', minEdition: 'lite',
    thresholds: { warn: 5, bad: 20, dir: 'up' } },
]

export const TEMPLATES = {
  salud: ['latency_p95', 'ttft_p95', 'tok_per_s', 'context_fill', 'tokens', 'truncations', 'model_loads'],
  hardware: ['vram_used_pct', 'gpu_temp_c', 'gpu_power_w', 'gpu_util_pct'],
}

export function widgetsFor(template, edition = 'lite') {
  const ids = TEMPLATES[template] || TEMPLATES.salud
  const byId = new Map(WIDGETS.map(w => [w.id, w]))
  return ids.map(id => byId.get(id)).filter(w => w && (edition === 'pro' || w.minEdition === 'lite'))
}

/** 'ok' | 'warn' | 'bad' | 'none' según umbrales; sin valor = 'none' (no se pinta de verde). */
export function thresholdState(value, th) {
  if (value == null || !Number.isFinite(value)) return 'none'
  if (!th) return 'ok'
  if (th.dir === 'down') return value <= th.bad ? 'bad' : value <= th.warn ? 'warn' : 'ok'
  return value >= th.bad ? 'bad' : value >= th.warn ? 'warn' : 'ok'
}

export function formatValue(v, unit) {
  if (v == null || !Number.isFinite(v)) return '—'
  if (unit === 'ms') return v >= 1000 ? (v / 1000).toFixed(v >= 10000 ? 0 : 1) + ' s' : Math.round(v) + ' ms'
  if (unit === '%') return v.toFixed(v < 10 ? 1 : 0) + ' %'
  if (unit === '°C') return Math.round(v) + ' °C'
  if (unit === 'W') return Math.round(v) + ' W'
  if (unit === 'tok/s') return v.toFixed(1) + ' tok/s'
  if (unit === 'tokens') return v >= 1e6 ? (v / 1e6).toFixed(1) + ' M' : v >= 1e3 ? (v / 1e3).toFixed(1) + ' k' : String(Math.round(v))
  return v >= 1000 ? (v / 1000).toFixed(1) + ' k' : String(Math.round(v * 10) / 10)
}

/** Resumen de texto para lectores de pantalla (no solo color). */
export function summarize(title, series, unit, state) {
  if (!series?.length) return `${title}: sin datos en este periodo.`
  const vs = series.map(p => p.v)
  const last = vs[vs.length - 1]
  const max = Math.max(...vs), min = Math.min(...vs)
  const est = { ok: 'normal', warn: 'atención', bad: 'crítico', none: '' }[state] || ''
  return `${title}: último ${formatValue(last, unit)}, mínimo ${formatValue(min, unit)}, máximo ${formatValue(max, unit)}, ${vs.length} puntos${est ? ', estado ' + est : ''}.`
}
