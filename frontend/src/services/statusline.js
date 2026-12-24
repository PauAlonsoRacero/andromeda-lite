// statusline.js — CC-17: línea de estado con segmentos integrados (lista blanca; no se ejecutan guiones). Puro: `node --test`.
// Lo calcula la interfaz con sus señales reactivas, así que cambiar de modelo o de modo se refleja al instante (sin ir al servidor).
import { meter } from './contextMeter.js'

export const SEGMENTS = ['model', 'mode', 'context', 'speed', 'memory', 'session_time']
export const DEFAULT_SEGMENTS = ['model', 'mode', 'context', 'speed']

const fmtBytes = (n) => (!Number.isFinite(n) || n <= 0 ? null : n >= 2 ** 30 ? `${(n / 2 ** 30).toFixed(1)} GB` : `${Math.round(n / 2 ** 20)} MB`)
const fmtTime = (ms) => { const m = Math.floor(ms / 60000); return m >= 60 ? `${Math.floor(m / 60)}h${String(m % 60).padStart(2, '0')}` : `${m}m` }

/** Segmentos con valor. Lo que no se sabe no se pinta (nunca «0%» inventado). `order` = lista elegida; lo desconocido se descarta. */
export function buildSegments(v, order = DEFAULT_SEGMENTS, { now = Date.now() } = {}) {
  const out = []
  for (const id of order) {
    if (!SEGMENTS.includes(id) || out.some((o) => o.id === id)) continue
    let text = null
    if (id === 'model') text = v.model || v.context?.model || null
    else if (id === 'mode') text = v.mode || null
    else if (id === 'context') { const m = meter(v.context, { currentModel: v.model || null }); text = m.status === 'unknown' ? null : `ctx ${Math.round(m.ratio * 100)}%${m.status === 'stale' ? '*' : ''}` }
    else if (id === 'speed') text = Number.isFinite(v.tokPerSec) && v.tokPerSec > 0 ? `${v.tokPerSec.toFixed(1)} tok/s` : null
    else if (id === 'memory') text = fmtBytes(v.memoryBytes)
    else if (id === 'session_time') text = v.startedAt ? fmtTime(Math.max(0, now - v.startedAt)) : null
    if (text) out.push({ id, text: String(text).slice(0, 60) })
  }
  return out
}
export const formatLine = (segs, sep = ' · ') => segs.map((s) => s.text).join(sep)
/** Config del servidor → lista de segmentos válida (si algo viene mal, los de siempre). */
export const pickOrder = (cfg) => { const l = Array.isArray(cfg?.segments) ? cfg.segments.filter((s) => SEGMENTS.includes(s)) : []; return l.length ? l : DEFAULT_SEGMENTS }
