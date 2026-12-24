/**
 * chartspec.js — Gráficos declarativos en la respuesta (1.3, C46).
 *
 * El modelo escribe un bloque ```chart con JSON; aquí se VALIDA y se calcula la
 * geometría. Nunca se ejecuta ni se inyecta HTML/JS del modelo: el componente
 * dibuja SVG con nodos de texto. Si el JSON no cumple el esquema, el llamador
 * muestra el bloque como código normal (nada falla en silencio ni se adivina).
 *
 * Esquema:
 *   { type: 'bar'|'line'|'pie'|'scatter', title?, unit?, xLabel?, yLabel?,
 *     labels?: string[],                       // bar, line, pie
 *     series: [{ name?, values?: number[],     // bar, line, pie (una sola serie)
 *                points?: [{x,y}] }],          // scatter
 *     xUnit?,                                  // 1.2 (v5), todo opcional:
 *     annotations?: [{ kind: 'event'|'anomaly', at, text } | { kind: 'line'|'target', value, text } | { kind: 'range', from, to, text }],
 *     band?: { kind: 'ci95'|'se'|'pi95'|'range', series?, lower: number[], upper: number[] },
 *     source?: { file, x, y, agg, where?, sort?, sheet? } }   // los datos los calcula Andromeda (POST /api/viz/resolve)
 *
 * El backend valida el mismo contrato en app/viz/schema.py; las dos partes pasan tests/fixtures/viz/contrato.json.
 */
export const CHART_LIMITS = { chars: 20000, title: 120, name: 40, unit: 16, label: 40, labels: 60, series: 6, points: 200, slices: 12,
  annotations: 8, text: 80, where: 6, resolved: 400 }
export const CHART_TYPES = ['bar', 'line', 'pie', 'scatter']
export const AGGS = ['sum', 'avg', 'count', 'min', 'max']
const WHERE_OPS = ['=', '!=', '<', '<=', '>', '>=']
export const BANDS = ['ci95', 'se', 'pi95', 'range']
export const ANNOTATIONS = ['event', 'anomaly', 'line', 'target', 'range']

const limpio = (s, max) => String(s ?? '').replace(/[\u0000-\u001f\u007f]/g, ' ').trim().slice(0, max)
const num = (v) => typeof v === 'number' && Number.isFinite(v)
const objeto = (v) => !!v && typeof v === 'object' && !Array.isArray(v)
const exige = (ok, msg) => { if (!ok) throw new Error(msg) }

// Reparar es solo sintaxis (vallas, comentarios, comas finales) y nombres de Chart.js. Nunca se rellena ni se convierte una cifra.
function arreglaTexto(text) {
  const sin = text.replace(/^\s*```\w*\s*|\s*```\s*$/g, '')
    .split(/("(?:[^"\\]|\\.)*")/).map((p, i) => i % 2 ? p : p.replace(/\/\*[\s\S]*?\*\/|\/\/[^\n]*/g, '')).join('')
  return sin.replace(/("(?:[^"\\]|\\.)*")|,(\s*[\]}])/g, (m, cadena, cierre) => cadena ?? cierre)
}
function arreglaNombres(raw) {
  const out = { ...raw }
  if (!('series' in out) && objeto(out.data)) {
    const d = out.data
    delete out.data
    if (!('labels' in out)) out.labels = d.labels
    out.datasets = d.datasets
  }
  if (!('series' in out) && Array.isArray(out.datasets)) {
    out.series = out.datasets.filter(objeto).map(s => ({ name: s.label, [out.type === 'scatter' ? 'points' : 'values']: s.data }))
    delete out.datasets
  }
  return out
}

export function parseChart(text) {
  if (typeof text !== 'string' || !text.trim()) return { ok: false, error: 'vacío' }
  if (text.length > CHART_LIMITS.chars) return { ok: false, error: 'demasiado grande' }
  let raw
  try { raw = JSON.parse(text) } catch {
    try { raw = JSON.parse(arreglaTexto(text)) } catch { return { ok: false, error: 'JSON no válido' } }
  }
  if (!objeto(raw)) return { ok: false, error: 'se esperaba un objeto' }
  return checkChart(arreglaNombres(raw))
}

function origen(raw) {
  exige(objeto(raw), 'origen no válido')
  const file = raw.file
  exige(typeof file === 'string' && file.trim() && file.length <= 400 && !file.includes('://') && !file.startsWith('//') && !/[\u0000-\u001f\u007f]/.test(file), 'origen sin archivo local')
  const out = { file: file.trim(), x: limpio(raw.x, 120), y: limpio(raw.y, 120), agg: String(raw.agg || 'sum').toLowerCase(), where: [] }
  exige(out.x, 'origen sin columna x')
  exige(AGGS.includes(out.agg), 'agregación desconocida')
  exige(out.y || out.agg === 'count', 'origen sin columna y')
  if (raw.sheet) out.sheet = limpio(raw.sheet, 31)
  if (raw.sort === 'x' || raw.sort === 'value') out.sort = raw.sort
  const where = raw.where || []
  exige(Array.isArray(where) && where.length <= CHART_LIMITS.where, 'filtros no válidos')
  for (const w of where) {
    exige(objeto(w) && limpio(w.col, 120) && WHERE_OPS.includes(w.op ?? '=') && (num(w.value) || typeof w.value === 'string'), 'filtro no válido')
    out.where.push({ col: limpio(w.col, 120), op: w.op ?? '=', value: num(w.value) ? w.value : w.value.slice(0, 200) })
  }
  return out
}

function anotaciones(raw, spec) {
  if (raw == null) return []
  exige(Array.isArray(raw) && raw.length <= CHART_LIMITS.annotations, 'anotaciones no válidas')
  exige(!raw.length || spec.type !== 'pie', 'un circular no lleva anotaciones')
  const sitio = (v) => {
    if (spec.type === 'scatter') { exige(num(v), 'anotación fuera del eje'); return v }
    v = limpio(v, CHART_LIMITS.label)
    exige(!spec.labels.length || spec.labels.includes(v), 'anotación fuera del eje')
    return v
  }
  return raw.map(a => {
    exige(objeto(a) && ANNOTATIONS.includes(a.kind), 'anotación desconocida')
    const kind = a.kind, text = limpio(a.text, CHART_LIMITS.text)
    exige(text, 'anotación sin texto')
    if (kind === 'line' || kind === 'target') { exige(num(a.value), 'anotación sin valor'); return { kind, value: a.value, text } }
    if (kind === 'range') return { kind, from: sitio(a.from), to: sitio(a.to), text }
    return { kind, at: sitio(a.at), text }
  })
}

function banda(raw, spec) {
  exige(objeto(raw) && BANDS.includes(raw.kind), 'banda sin nombre conocido')
  exige(spec.type === 'line' && spec.series.length, 'la banda es solo para líneas')
  const si = raw.series ?? 0, { lower, upper } = raw, n = spec.labels.length
  exige(Number.isInteger(si) && si >= 0 && si < spec.series.length, 'banda sin serie')
  exige(Array.isArray(lower) && Array.isArray(upper) && lower.length === n && upper.length === n && [...lower, ...upper].every(num), 'la banda no coincide con las etiquetas')
  exige(lower.every((v, i) => v <= upper[i]), 'banda invertida')
  return { kind: raw.kind, series: si, lower: lower.slice(), upper: upper.slice() }
}

/** Valida un objeto ya leído. `resolved`: datos calculados por Andromeda desde un archivo (una línea admite más puntos). */
export function checkChart(raw, { resolved = false } = {}) {
  try { return { ok: true, spec: normaliza(raw, resolved) } } catch (e) { return { ok: false, error: e.message } }
}

function normaliza(raw, resolved) {
  const type = String(raw.type || '').toLowerCase()
  exige(CHART_TYPES.includes(type), 'tipo desconocido')
  const spec = { type, title: limpio(raw.title, CHART_LIMITS.title), unit: limpio(raw.unit, CHART_LIMITS.unit), xUnit: limpio(raw.xUnit, CHART_LIMITS.unit),
                 xLabel: limpio(raw.xLabel, CHART_LIMITS.name), yLabel: limpio(raw.yLabel, CHART_LIMITS.name), labels: [], series: [] }
  if (raw.source != null) {
    exige(type !== 'scatter', 'un gráfico con origen es de barras, líneas o circular')
    spec.source = origen(raw.source)
  }
  if (spec.source && !raw.series?.length) {                 // aún sin datos: se piden al pulsar «Cargar datos»
    spec.annotations = anotaciones(raw.annotations, spec)
    exige(raw.band == null, 'la banda necesita datos')
    return spec
  }
  exige(Array.isArray(raw.series) && raw.series.length > 0, 'faltan series')
  exige(raw.series.length <= CHART_LIMITS.series, 'demasiadas series')
  if (type === 'scatter') {
    spec.series = raw.series.map((s, i) => {
      exige(Array.isArray(s?.points) && s.points.length > 0, 'serie sin puntos')
      exige(s.points.length <= CHART_LIMITS.points, 'demasiados puntos')
      exige(s.points.every(p => p && num(p.x) && num(p.y)), 'punto no numérico')
      return { name: limpio(s.name, CHART_LIMITS.name) || `S${i + 1}`, points: s.points.map(p => ({ x: p.x, y: p.y })) }
    })
  } else {
    exige(Array.isArray(raw.labels) && raw.labels.length > 0, 'faltan etiquetas')
    const max = type === 'pie' ? CHART_LIMITS.slices : resolved && type === 'line' ? CHART_LIMITS.resolved : CHART_LIMITS.labels
    exige(raw.labels.length <= max, 'demasiadas etiquetas')
    spec.labels = raw.labels.map(l => limpio(l, CHART_LIMITS.label))
    exige(type !== 'line' || spec.labels.length >= 2, 'una línea necesita 2 puntos')
    exige(type !== 'pie' || raw.series.length === 1, 'un gráfico circular tiene una sola serie')
    spec.series = raw.series.map((s, i) => {
      exige(Array.isArray(s?.values) && s.values.length === spec.labels.length, 'los valores no coinciden con las etiquetas')
      exige(s.values.every(num), 'valor no numérico')
      exige(type !== 'pie' || s.values.every(v => v >= 0), 'valores negativos en un circular')
      return { name: limpio(s.name, CHART_LIMITS.name) || `S${i + 1}`, values: s.values.slice() }
    })
    exige(type !== 'pie' || spec.series[0].values.reduce((a, b) => a + b, 0) > 0, 'suma cero')
  }
  spec.annotations = anotaciones(raw.annotations, spec)
  if (raw.band != null) spec.band = banda(raw.band, spec)
  return spec
}

/** Avisos de lectura (mismos códigos que app/viz/schema.py). No bloquean: se enseñan bajo el gráfico. */
export function lintChart(spec) {
  const out = [], k = spec.type
  if (!spec.title) out.push('no_title')
  if (!spec.unit && !spec.yLabel && k !== 'pie') out.push('no_unit')
  if (k === 'scatter' && !(spec.xLabel && spec.yLabel)) out.push('no_axes')
  if (spec.series.length > 5) out.push('many_series')
  if (k === 'pie' && spec.labels.length > 6) out.push('many_slices')
  if (k === 'bar' && spec.labels.length * Math.max(1, spec.series.length) > 40) out.push('dense')
  return out
}

/** Escala «bonita»: límites y paso redondos (1, 2, 5 × 10ⁿ). */
export function niceScale(min, max, ticks = 5) {
  if (!(Number.isFinite(min) && Number.isFinite(max))) return { min: 0, max: 1, step: 0.25, ticks: [0, 0.25, 0.5, 0.75, 1] }
  if (min === max) { max = min + (min === 0 ? 1 : Math.abs(min) * 0.1); }
  const bruto = (max - min) / Math.max(1, ticks)
  const pot = 10 ** Math.floor(Math.log10(bruto))
  const f = bruto / pot
  const step = (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * pot
  const lo = Math.floor(min / step) * step
  const hi = Math.ceil(max / step) * step
  const out = []
  for (let v = lo; v <= hi + step / 2; v += step) out.push(Math.round(v / step) * step)
  return { min: lo, max: hi, step, ticks: out }
}

export function fmt(n) {
  if (!Number.isFinite(n)) return '–'
  const a = Math.abs(n)
  if (a >= 1e9) return +(n / 1e9).toFixed(2) + 'G'
  if (a >= 1e6) return +(n / 1e6).toFixed(2) + 'M'
  if (a >= 1e4) return +(n / 1e3).toFixed(1) + 'k'
  return String(+n.toFixed(a < 1 ? 3 : 2))
}

const M = { l: 44, r: 12, t: 12, b: 34 }

/** Geometría de barras/líneas/dispersión en un lienzo W×H (todo numérico; el componente solo dibuja). */
export function layoutXY(spec, W = 640, H = 300) {
  const iw = W - M.l - M.r, ih = H - M.t - M.b
  // Posición de las anotaciones: `sitio` traduce una etiqueta (o un número, en dispersión) a píxeles del eje X.
  const notas = (sitio, medio = 0) => (spec.annotations || []).map(a => {
    if (a.kind === 'line' || a.kind === 'target') return { ...a, y: Y(a.value) }
    if (a.kind === 'range') {
      const p = [sitio(a.from), sitio(a.to)].sort((p1, p2) => p1 - p2)
      return { ...a, x1: Math.max(M.l, p[0] - medio), x2: Math.min(M.l + iw, p[1] + medio) }
    }
    return { ...a, x: sitio(a.at) }
  })
  let ys = []
  if (spec.type === 'scatter') ys = spec.series.flatMap(s => s.points.map(p => p.y))
  else ys = spec.series.flatMap(s => s.values)
  if (spec.band) ys = [...ys, ...spec.band.lower, ...spec.band.upper]
  ys = [...ys, ...(spec.annotations || []).filter(a => a.kind === 'line' || a.kind === 'target').map(a => a.value)]
  let lo = Math.min(...ys), hi = Math.max(...ys)
  if (spec.type === 'bar') { lo = Math.min(lo, 0); hi = Math.max(hi, 0) }
  const sy = niceScale(lo, hi)
  const Y = (v) => M.t + ih - ((v - sy.min) / (sy.max - sy.min)) * ih
  const out = { W, H, plot: { x: M.l, y: M.t, w: iw, h: ih }, yTicks: sy.ticks.map(v => ({ v, y: Y(v) })), zeroY: Y(0) }

  if (spec.type === 'scatter') {
    const xs = spec.series.flatMap(s => s.points.map(p => p.x))
    const sx = niceScale(Math.min(...xs), Math.max(...xs))
    const X = (v) => M.l + ((v - sx.min) / (sx.max - sx.min)) * iw
    out.xTicks = sx.ticks.map(v => ({ v, x: X(v) }))
    out.series = spec.series.map(s => ({ name: s.name, pts: s.points.map(p => ({ x: X(p.x), y: Y(p.y), vx: p.x, vy: p.y })) }))
    out.notes = notas(X)
    return out
  }

  const n = spec.labels.length
  if (spec.type === 'bar') {
    const band = iw / n, ns = spec.series.length
    const gap = Math.min(10, band * 0.2), bw = Math.max(2, Math.min(56, (band - gap) / ns))
    const start = (band - bw * ns) / 2                      // el grupo de barras va centrado en su banda
    out.xTicks = spec.labels.map((l, i) => ({ label: l, x: M.l + band * i + band / 2 }))
    out.series = spec.series.map((s, si) => ({
      name: s.name,
      bars: s.values.map((v, i) => {
        const x = M.l + band * i + start + bw * si
        const y1 = Y(v), y0 = out.zeroY
        return { x, y: Math.min(y0, y1), w: bw, h: Math.abs(y0 - y1), v, label: spec.labels[i] }
      }),
    }))
    out.notes = notas(l => M.l + band * spec.labels.indexOf(l) + band / 2, band / 2)
    return out
  }
  // line
  const X = (i) => M.l + (i / (n - 1)) * iw
  out.xTicks = spec.labels.map((l, i) => ({ label: l, x: X(i) }))
  out.series = spec.series.map(s => {
    const pts = s.values.map((v, i) => ({ x: X(i), y: Y(v), v, label: spec.labels[i] }))
    return { name: s.name, pts, d: pts.map((p, i) => `${i ? 'L' : 'M'}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ') }
  })
  out.notes = notas(l => X(spec.labels.indexOf(l)))
  if (spec.band) {
    const lado = (vals) => vals.map((v, i) => `${X(i).toFixed(1)},${Y(v).toFixed(1)}`)
    out.band = { series: spec.band.series, d: `M${lado(spec.band.upper).join(' L')} L${lado(spec.band.lower).reverse().join(' L')} Z` }
  }
  return out
}

/** Sectores de un gráfico circular: ángulos, ruta SVG y porcentaje. */
export function layoutPie(spec, R = 100) {
  const vals = spec.series[0].values
  const total = vals.reduce((a, b) => a + b, 0)
  let a0 = -Math.PI / 2
  return vals.map((v, i) => {
    const frac = v / total
    const a1 = a0 + frac * Math.PI * 2
    const big = a1 - a0 > Math.PI ? 1 : 0
    const p = (a) => [(R * Math.cos(a)).toFixed(2), (R * Math.sin(a)).toFixed(2)]
    let d
    if (frac >= 0.9999) d = `M0,${-R} A${R},${R} 0 1 1 0,${R} A${R},${R} 0 1 1 0,${-R} Z`
    else if (frac <= 0) d = ''
    else { const [x0, y0] = p(a0), [x1, y1] = p(a1); d = `M0,0 L${x0},${y0} A${R},${R} 0 ${big} 1 ${x1},${y1} Z` }
    const mid = (a0 + a1) / 2
    const out = { label: spec.labels[i], v, pct: frac * 100, d, lx: (R * 0.62 * Math.cos(mid)), ly: (R * 0.62 * Math.sin(mid)) }
    a0 = a1
    return out
  })
}

/** Resumen en texto para lectores de pantalla. */
export function chartSummary(spec) {
  const t = spec.title || spec.type
  if (spec.type === 'scatter') return `${t}: ${spec.series.map(s => `${s.name}, ${s.points.length} puntos`).join('; ')}`
  if (spec.type === 'pie') return `${t}: ${spec.labels.map((l, i) => `${l} ${fmt(spec.series[0].values[i])}${spec.unit}`).join(', ')}`
  return `${t}: ${spec.series.map(s => `${s.name} (${spec.labels.map((l, i) => `${l} ${fmt(s.values[i])}${spec.unit}`).join(', ')})`).join('; ')}`
}
