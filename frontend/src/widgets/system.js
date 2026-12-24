/**
 * system.js — Lógica pura del panel de recursos (memoria y disco). Sin DOM.
 * Umbrales de pauta general: RAM usada ≥ 85 % atención, ≥ 95 % crítico; disco libre ≤ 15 % atención, ≤ 5 % crítico.
 * Un dato que no se pudo leer (null) NO se pinta como 0 ni como «normal».
 */
export const SYS_THRESHOLDS = {
  ram: { warn: 85, bad: 95, dir: 'up' },
  disk: { warn: 15, bad: 5, dir: 'down' },     // sobre el % LIBRE
}

const GB = 1024 ** 3
export const fmtBytes = (b) => {
  if (b == null || !Number.isFinite(b)) return '—'
  if (b >= GB) return (b / GB).toFixed(b >= 10 * GB ? 0 : 1) + ' GB'
  if (b >= 1024 ** 2) return Math.round(b / 1024 ** 2) + ' MB'
  return Math.round(b / 1024) + ' kB'
}

/** Tarjetas a partir de la lectura de /api/metrics/system/live. */
export function systemCards(d) {
  if (!d) return []
  const ram = d.ram, swap = d.swap, disk = d.disk
  const cards = [
    { id: 'ram', value: ram ? ram.used_pct : null, unit: '%', sub: ram ? `${fmtBytes(ram.total - ram.available)} / ${fmtBytes(ram.total)}` : null, th: SYS_THRESHOLDS.ram },
    { id: 'swap', value: swap && swap.used_pct != null ? swap.used_pct : null, unit: '%', sub: swap && swap.total === 0 ? 'sin swap' : null, th: null },
    { id: 'disk', value: disk ? disk.free_pct : null, unit: '%', sub: disk ? `${fmtBytes(disk.free)} / ${fmtBytes(disk.total)}` : null, th: SYS_THRESHOLDS.disk },
    { id: 'proc', value: d.process_rss, unit: 'B', sub: null, th: null },
    { id: 'data', value: d.data ? d.data.bytes : null, unit: 'B', sub: d.data ? (d.data.partial ? '≥ ' : '') + d.data.files + ' archivos' : null, th: null },
    { id: 'models', value: d.models ? d.models.bytes : null, unit: 'B', sub: d.models ? (d.models.partial ? '≥ ' : '') + d.models.files + ' archivos' : null, th: null },
  ]
  if (d.facts != null) cards.push({ id: 'facts', value: d.facts, unit: 'n', sub: null, th: null })
  return cards
}

export function formatSys(v, unit) {
  if (v == null || !Number.isFinite(v)) return '—'
  if (unit === '%') return v.toFixed(v < 10 ? 1 : 0) + ' %'
  if (unit === 'B') return fmtBytes(v)
  return String(Math.round(v))
}

/** Modelos cargados en Ollama → texto corto; size_vram/size = parte en GPU. */
export function loadedSummary(list) {
  if (!Array.isArray(list)) return null
  return list.map(m => {
    const pct = m.size ? Math.round((100 * (m.size_vram || 0)) / m.size) : null
    return { model: m.model, size: m.size, gpuPct: pct }
  })
}

const EMB_RE = /embed|bge-|bge:|e5-|gte-|minilm|mxbai|snowflake-arctic|nomic-bert|arctic-embed/i

/** Separa lo cargado en LLM y modelos de embeddings (estos forman parte de la app y no cuentan como LLM). `multi` = más de un LLM. */
export function splitLoaded(list) {
  const all = loadedSummary(list)
  if (!all) return null
  const embeddings = all.filter(m => EMB_RE.test(m.model || ''))
  const llms = all.filter(m => !EMB_RE.test(m.model || ''))
  return { llms, embeddings, multi: llms.length > 1 }
}
