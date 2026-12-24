/**
 * agent.js — Lógica pura de la cascada del agente y de las barras por herramienta (MLOps fase 2).
 * Sin DOM: se prueba con node.
 */
import { formatValue } from './registry.js'

const MIN_W = 0.8   // % mínimo de ancho para que un paso muy corto siga viéndose

/** Posición de cada paso en % del tiempo total del turno. Un paso nunca sale del carril. */
export function layoutSpans(spans, totalMs) {
  const total = Math.max(1, Number(totalMs) || 0, ...(spans || []).map(s => (s.start_ms || 0) + (s.ms || 0)))
  return (spans || []).map(s => {
    const left = Math.min(100 - MIN_W, Math.max(0, (s.start_ms / total) * 100))
    const width = Math.max(MIN_W, Math.min(100 - left, (s.ms / total) * 100))
    const state = s.denied ? 'denied' : s.ok ? 'ok' : 'error'
    return { ...s, left, width, state }
  })
}

const ES = { model: 'Modelo', tool: 'Herramienta', starts: 'empieza a los', lasts: 'dura', ok: 'correcto', error: 'con error', denied: 'denegado' }

/** Texto para lectores de pantalla y tooltip. `L` = etiquetas traducidas (por defecto, español). */
export function describeSpan(s, L = ES) {
  const state = s.state || (s.denied ? 'denied' : s.ok ? 'ok' : 'error')
  return `${s.kind === 'llm' ? L.model : L.tool} ${s.name}, ${L.starts} ${formatValue(s.start_ms, 'ms')}, ${L.lasts} ${formatValue(s.ms, 'ms')}, ${L[state]}`
}

/** Resumen de un turno: tiempo en modelo vs. herramientas, pasos con error. */
export function runSummary(spans, totalMs) {
  const llm = spans.filter(s => s.kind === 'llm').reduce((a, s) => a + s.ms, 0)
  const tools = spans.filter(s => s.kind === 'tool' && !s.denied).reduce((a, s) => a + s.ms, 0)
  const errors = spans.filter(s => !s.ok && !s.denied).length
  const denied = spans.filter(s => s.denied).length
  return { llm, tools, errors, denied, total: totalMs, other: Math.max(0, totalMs - llm - tools) }
}

/** Estado de una herramienta por su tasa de error; sin llamadas o con pocas, no se juzga. */
export function toolState(t) {
  if (t.error_rate == null || t.low_sample) return 'none'
  return t.error_rate >= 25 ? 'bad' : t.error_rate >= 5 ? 'warn' : 'ok'
}

/** Ancho de la barra de llamadas respecto a la herramienta más usada (0..100). */
export function barWidths(tools) {
  const max = Math.max(1, ...tools.map(t => t.calls))
  return tools.map(t => ({ ...t, pct: Math.max(t.calls ? 2 : 0, Math.round((t.calls / max) * 100)) }))
}
