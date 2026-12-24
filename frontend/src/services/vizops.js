/**
 * vizops.js — operaciones puras sobre un gráfico del chat (1.2): lectura a medio escribir, anonimizar, cambiar de tipo,
 * selección enlazada y órdenes cortas por voz. Sin DOM y sin red; se prueba en node.
 */
import { parseChart, checkChart, fmt } from './chartspec.js'

/** Gráfico mientras el modelo aún escribe: se cierra el JSON por donde va y se recortan las series a la misma longitud. null si no hay nada fiable. */
export function parsePartial(text) {
  if (typeof text !== 'string' || text.length > 20000) return null
  const pila = [], cortes = []                               // cortes: posiciones donde el valor anterior está completo
  let cadena = false, esc = false
  for (let i = 0; i < text.length; i++) {
    const c = text[i]
    if (cadena) { if (esc) esc = false; else if (c === '\\') esc = true; else if (c === '"') cadena = false; continue }
    if (c === '"') cadena = true
    else if (c === '{' || c === '[') pila.push(c === '{' ? '}' : ']')
    else if (c === '}' || c === ']') { pila.pop(); cortes.push([i + 1, pila.slice()]) }
    else if (c === ',') cortes.push([i, pila.slice()])       // un número solo se da por terminado cuando llega su coma
  }
  for (const [pos, abiertos] of cortes.reverse().slice(0, 4)) {
    let raw
    try { raw = JSON.parse(text.slice(0, pos) + abiertos.reverse().join('')) } catch { continue }
    if (raw?.source || !Array.isArray(raw?.series)) return null
    let series = raw.series.filter(s => (s?.values || s?.points)?.length)
    if (raw.type === 'scatter') return series.length ? ok(checkChart({ ...raw, series, annotations: null, band: null })) : null
    if (raw.type === 'pie') return null                      // con sectores a medias los porcentajes serían falsos
    const n = Math.min(raw.labels?.length || 0, ...series.map(s => s.values?.length || 0))
    if (!series.length || n < 2) return null
    series = series.map(s => ({ ...s, values: s.values.slice(0, n) }))
    return ok(checkChart({ ...raw, labels: raw.labels.slice(0, n), series, annotations: null, band: null }))
  }
  return null
}
const ok = (r) => (r.ok ? r.spec : null)

/** Tipos a los que se puede pasar sin perder ni inventar datos. */
export function switchableTypes(spec) {
  if (spec.type === 'scatter' || !spec.series.length) return []
  const uno = spec.series.length === 1, v = uno ? spec.series[0].values : []
  return ['bar', ...(spec.labels.length > 1 ? ['line'] : []),
    ...(uno && !spec.annotations.length && spec.labels.length <= 12 && v.every(x => x >= 0) && v.some(x => x > 0) ? ['pie'] : [])].filter(t => t !== 'bar' || spec.labels.length <= 60)
}
export function switchType(spec, type) {
  if (!switchableTypes(spec).includes(type)) return spec
  const { band, ...rest } = spec
  return { ...rest, type, ...(band && type === 'line' ? { band } : {}) }
}

// ── Anonimizar ──
// Sin un modelo que reconozca nombres, adivinar cuáles son personas o empresas dejaría escapar algunos. Por eso se cambian TODAS las
// etiquetas de texto y los nombres de serie, y en los textos libres además correos, IBAN, documentos, teléfonos e IP.
const PII = [
  ['EMAIL', /[\w.+-]+@[\w-]+(?:\.[\w-]+)+/g], ['IBAN', /\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b/g], ['ID', /\b(?:\d{8}-?[A-Z]|[XYZ]-?\d{7}-?[A-Z])\b/g],
  ['CARD', /\b(?:\d{4}[ -]?){3}\d{4}\b/g], ['IP', /\b(?:\d{1,3}\.){3}\d{1,3}\b/g], ['PHONE', /(?:\+\d{1,3}[ -]?)?\b\d{3}(?:[ -]?\d{2,3}){2,3}\b/g],
]
// Meses completos o abreviados, nunca por prefijo: con «mar…» pasarían sin ocultar Marta, Mario o Marc.
const MES = '(?:' + ('ene enero feb febrero mar marzo abr abril may mayo jun junio jul julio ago agosto sep sept set septiembre oct octubre nov noviembre dic diciembre '
  + 'jan january february march apr april june july aug august september october november dec december '
  + 'gen gener febrer març maig juny juliol agost setembre novembre des desembre '
  + 'janv janvier févr février mars avr avril mai juin juil juillet août septembre octobre déc décembre '
  + 'januar februar mär märz juni juli okt oktober dez dezember').split(' ').join('|') + ')\\.?'
const NEUTRA = new RegExp(`^(?:[\\d\\s.,:/%+<>=–-]+|[TQ][1-4]|S[1-6]|${MES}|\\d{1,2}月)(?:[\\s/-]+\\d{2,4})?$`, 'i')

export function maskSpec(spec, names = { item: 'ELEMENTO', series: 'SERIE' }) {
  // Abril, Julio o June también son personas: solo se dejan si TODAS las etiquetas son fechas o números.
  const calendario = spec.labels.length > 0 && spec.labels.every(l => NEUTRA.test(l))
  const mapa = new Map(), vistos = {}
  const alias = (v, tipo, siempre = false) => {
    if (!v || (!siempre && calendario && NEUTRA.test(v))) return v
    if (!mapa.has(v)) { vistos[tipo] = (vistos[tipo] || 0) + 1; mapa.set(v, `${tipo}_${vistos[tipo]}`) }
    return mapa.get(v)
  }
  const labels = spec.labels.map(l => alias(l, names.item))
  const series = spec.series.map(s => ({ ...s, name: /^\d{4}$/.test(s.name) ? s.name : alias(s.name, names.series) }))
  const literales = [...mapa.keys()].sort((a, b) => b.length - a.length)
  const libre = (t) => {
    let s = t || ''
    for (const l of literales) s = s.split(l).join(mapa.get(l))
    for (const [tipo, re] of PII) s = s.replace(re, m => alias(m, tipo, true))
    return s
  }
  const { source, ...rest } = spec                            // la consulta puede llevar nombres en los filtros
  const annotations = spec.annotations.map(a => ({ ...a, text: libre(a.text), ...('at' in a ? { at: mapa.get(a.at) ?? a.at } : {}),
    ...('from' in a ? { from: mapa.get(a.from) ?? a.from, to: mapa.get(a.to) ?? a.to } : {}) }))
  return { ...rest, title: libre(spec.title), xLabel: libre(spec.xLabel), yLabel: libre(spec.yLabel), labels, series, annotations }
}

// ── Selección enlazada ──
/** Valores del gráfico j cuando se elige `valor` en el gráfico i, a partir del cubo del backend. Lo que no tiene filas queda en 0 (suma, cuenta) o fuera. */
export function brushSpec(cube, i, valor, j, spec) {
  const filas = cube?.pairs?.[`${i}>${j}`]
  if (!filas) return null
  const agg = spec.source.agg, por = new Map()
  for (const [a, b, suma, n, mn, mx] of filas) if (a === valor) por.set(b, { sum: suma, count: n, min: mn, max: mx, avg: n ? suma / n : null }[agg])
  const labels = [], values = []
  spec.labels.forEach((l) => {
    const v = por.get(l) ?? (agg === 'sum' || agg === 'count' ? 0 : null)
    if (v != null) { labels.push(l); values.push(v) }
  })
  return { labels, values }
}

/** Frase para preguntar por un dato. Solo datos del gráfico; la pregunta la escribe la persona. */
export function pointText(spec, p, plantilla) {
  const v = p.x !== undefined ? `(${fmt(p.x)}, ${fmt(p.y)})` : `${p.value}${spec.unit ? ' ' + spec.unit : ''}`
  return plantilla.replace('{title}', spec.title || spec.type).replace('{point}', [p.series, p.label].filter(Boolean).join(' · ')).replace('{value}', v)
}

// ── Órdenes cortas ──
// Solo frases completas y cortas: «pausa» manda sobre el gráfico, «haz una pausa y explícame…» es un mensaje normal.
const ORDENES = [
  ['pause', /^(pausa|para|pause|stop|pausar?|halt|暂停)$/], ['play', /^(play|reproduce|reproducir|continua|continue|reprodueix|lecture|weiter|播放|继续)$/],
  ['next', /^(siguiente( paso)?|next( step)?|seguent( pas)?|suivant|etape suivante|nachster( schritt)?|下一步)$/],
  ['restart', /^(reinicia|desde el principio|restart|reinicia-ho|recommence|von vorn|重新开始)$/],
  ['bar', /^((cambia|pasa|canvia|passa|switch|change) a |en |to )?(barras|bars?|barres|balken|柱状图)$/],
  ['line', /^((cambia|pasa|canvia|passa|switch|change) a |en |to )?(lineas?|lines?|linies|lignes?|linien?|折线图)$/],
  ['pie', /^((cambia|pasa|canvia|passa|switch|change) a |en |to )?(circular|tarta|pie|sectores|secteurs|kreis|饼图)$/],
  ['clear', /^(quita (la seleccion|el zoom)|clear( selection)?|treu la seleccio|effacer la selection|auswahl aufheben|取消选择)$/],
]
const ELEGIR = /^(?:haz zoom en|zoom en|elige|selecciona|fes zoom a|tria|zoom (?:in )?on|zoom to|select|zoome sur|choisis|zeig|wahle|选择)\s*(.+)$/
const plano = (s) => String(s || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[.!¡?¿,。！]+/g, '').replace(/\s+/g, ' ').trim()

export function vizCommand(text, labels = []) {
  const s = plano(text).replace(/^(change|switch) to /, '')
  if (!s || s.length > 60) return null
  for (const [cmd, re] of ORDENES) if (re.test(s)) return { cmd }
  const m = ELEGIR.exec(s)
  const label = m && labels.find(l => plano(l) === m[1].replace(/^(el|la|los|las|the|le|les|der|die|das) /, ''))
  return label ? { cmd: 'select', label } : null
}
