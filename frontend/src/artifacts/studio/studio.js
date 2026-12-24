/**
 * studio.js — lógica de los paneles de estilo, esquema y revisión, y sus llamadas a /api/studio. Sin DOM ni Solid: se prueba con `node --test`.
 */
import { readEvents } from '../shared/generate.js'

const J = { 'Content-Type': 'application/json' }

/** Llamada a /api/studio. Un fallo llega como Error con lo que dijo el servidor. */
export async function call(path, body, { method, signal, fetchFn = fetch } = {}) {
  const r = await fetchFn(`/api/studio${path}`, { method: method || (body ? 'POST' : 'GET'), ...(body ? { headers: J, body: JSON.stringify(body) } : {}), signal })
  const d = await r.json().catch(() => ({}))
  if (!r.ok) throw Object.assign(new Error(typeof d.detail === 'string' ? d.detail : `HTTP ${r.status}`), { status: r.status })
  return d
}
export const at = (aid, tail = '') => `/${encodeURIComponent(aid)}${tail}`

/** Imagen de una sección en una revisión. Con la revisión en la dirección, cambiar el artefacto cambia la imagen. */
export const viewUrl = (aid, section, rev, side = 1280) => `/api/studio${at(aid, '/view')}?${new URLSearchParams({ ...(section ? { section } : {}), rev, side })}`
export const slideUrl = (aid, n, rev) => `/api/studio${at(aid, '/slide')}?n=${n}&rev=${rev}`

// ── estilo ──
/** Tema con el que está hecho un artefacto; '' si no lleva ninguno. */
export const themeOf = (content) => String(content?.theme?.system || '')
export const BRAND_COLORS = ['primary', 'accent', 'background', 'text']
export const newBrand = (theme) => ({ name: '', theme: theme.id, colors: Object.fromEntries(BRAND_COLORS.map((k) => [k, theme.colors[k]])), fonts: { heading: theme.fonts.heading[0], body: theme.fonts.body[0] } })
/** Solo los campos que admite el servidor (una marca guardada trae además id, revisión y fecha). */
export const brandBody = (b) => ({ name: b.name.trim(), theme: b.theme, colors: b.colors, fonts: b.fonts || {}, ...(b.logo ? { logo: b.logo } : {}) })
/** Colores de muestra de un tema o de una marca (lo que la marca no dice lo pone su tema). */
export function swatches(x, themes) {
  const base = x.theme ? themes.find((t) => t.id === x.theme)?.colors || {} : {}
  const c = { ...base, ...x.colors }
  return [c.background, c.text, c.primary, c.accent]
}
export const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/webp']
/** Archivos de la empresa de los que se puede copiar la marca: llevan un tema con sus colores, su letra y su logotipo. */
export const BRAND_FILE = /\.(?:pptx|potx|docx|dotx)$/i
export const styleFile = (list) => Array.from(list || []).find((f) => IMAGE_TYPES.includes(f.type) || BRAND_FILE.test(f.name)) || null
export const imageFile = (list) => Array.from(list || []).find((f) => IMAGE_TYPES.includes(f.type)) || null

// ── esquema ──
/** Mueve una sección. Devuelve la misma lista si no hay cambio. */
export function move(list, from, to) {
  if (from === to || from < 0 || to < 0 || from >= list.length || to >= list.length) return list
  const out = [...list]
  out.splice(to, 0, out.splice(from, 1)[0])
  return out
}
export const patchSection = (bp, id, fields) => ({ ...bp, sections: bp.sections.map((s) => (s.id === id ? { ...s, ...fields } : s)) })
/** Quita una sección; la última se queda (un esquema vacío no se puede montar). */
export const removeSection = (bp, id) => (bp.sections.length > 1 ? { ...bp, sections: bp.sections.filter((s) => s.id !== id) } : bp)
/** Adónde va una sección al soltarla sobre otra, según la mitad en la que cae el puntero. */
export function dropIndex(from, over, below) {
  const to = over + (below ? 1 : 0)
  return from < to ? to - 1 : to
}
/** De qué entornos se puede hacer antes un esquema: los datos necesitan un archivo del que leer. */
export const canPlan = (a) => a.type !== 'data' || (!!a.content?.source && !String(a.content.source).startsWith('mcp:'))

// ── revisión ──
export const VISIONS = ['deuteranopia', 'protanopia', 'tritanopia', 'grayscale']
/** Matrices de Machado et al. (2009) en RGB lineal: las mismas con las que mide el servidor (vision/design_guard.py). */
export const MATRIX = {
  deuteranopia: [0.367322, 0.860646, -0.227968, 0.280085, 0.672501, 0.047413, -0.01182, 0.04294, 0.968881],
  protanopia: [0.152286, 1.052583, -0.204868, 0.114503, 0.786281, 0.099216, -0.003882, -0.048116, 1.051998],
  tritanopia: [1.255528, -0.076749, -0.178779, -0.078411, 0.930809, 0.147602, 0.004733, 0.691367, 0.3039],
  grayscale: [0.2126, 0.7152, 0.0722, 0.2126, 0.7152, 0.0722, 0.2126, 0.7152, 0.0722],
}
export const matrixValues = (k) => { const m = MATRIX[k]; return `${m.slice(0, 3).join(' ')} 0 0 ${m.slice(3, 6).join(' ')} 0 0 ${m.slice(6).join(' ')} 0 0 0 0 0 1 0` }

/** bien | regular | mal, con el mismo aprobado que usa el servidor. */
export const tone = (score, pass = 8.5) => (score >= pass ? 'ok' : score >= 6 ? 'mid' : 'bad')
/** Secciones con algo que mirar, de peor a mejor. */
export const problems = (res) => (res?.sections || []).filter((s) => s.findings.length).sort((a, b) => a.score - b.score)

/** Pide a Andromeda que corrija lo medido. Devuelve el último evento (done | error). */
export async function improve(aid, body, { signal, onEvent, fetchFn = fetch } = {}) {
  const r = await fetchFn(`/api/studio${at(aid, '/improve')}`, { method: 'POST', headers: J, body: JSON.stringify(body), signal })
  if (!r.ok) {
    const d = await r.json().catch(() => ({}))
    return { type: 'error', code: 'http', detail: typeof d.detail === 'string' ? d.detail : `HTTP ${r.status}` }
  }
  let last = null
  for await (const ev of readEvents(r.body)) { last = ev; onEvent?.(ev) }
  return ['done', 'error'].includes(last?.type) ? last : { type: 'error', code: 'model', detail: '' }
}

// ── complementos ──
/** Los que se pueden instalar o quitar aquí. Los que piden otra licencia u otro Python se explican en la documentación. */
export const usablePacks = (list) => (list || []).filter((x) => !['manual', 'blocked'].includes(x.state))
export const megabytes = (n) => Math.max(1, Math.round((n || 0) / 1e6))
export const chartUrl = (aid, ref, rev) => `/api/studio${at(aid, '/chart')}?${new URLSearchParams({ ref, rev })}`

// ── texto ↔ piezas de una diapositiva: una línea por elemento y «|» entre sus partes ──
const parts = (l) => l.split('|').map((x) => x.trim())
const cut = (s, n) => String(s || '').slice(0, n)
const lines = (t) => String(t || '').split('\n').map((l) => l.trim()).filter(Boolean)
const join = (xs) => { const a = [...xs]; while (a.length > 1 && !a.at(-1)) a.pop(); return a.join(' | ') }
export const kpisToText = (ks) => (ks || []).map((k) => join([k.value, k.label, k.delta || ''])).join('\n')
export const textToKpis = (t) => lines(t).slice(0, 3).map(parts).filter((p) => p[0] && p[1])
  .map(([v, l, d]) => ({ value: cut(v, 24), label: cut(l, 80), ...(d ? { delta: cut(d, 40) } : {}) }))
export const stepsToText = (xs) => (xs || []).map((s) => join([s.when || '', s.title, s.text || ''])).join('\n')
export const textToSteps = (t) => lines(t).slice(0, 6).map(parts).map((p) => (p.length === 1 ? ['', p[0]] : p)).filter((p) => p[1])
  .map(([w, ti, tx]) => ({ ...(w ? { when: cut(w, 30) } : {}), title: cut(ti, 80), ...(tx ? { text: cut(tx, 160) } : {}) }))
export const cardsToText = (xs) => (xs || []).map((s) => join([s.title, s.text || ''])).join('\n')
/** El icono elegido se conserva mientras la tarjeta siga llamándose igual. */
export const textToCards = (t, old = []) => lines(t).slice(0, 6).map(parts).filter((p) => p[0])
  .map(([ti, tx]) => { const icon = (old || []).find((o) => o.title === ti)?.icon; return { title: cut(ti, 60), ...(tx ? { text: cut(tx, 160) } : {}), ...(icon ? { icon } : {}) } })
export const tableToText = (t) => [t?.header || [], ...(t?.rows || [])].map((r) => r.join(' | ')).join('\n')
export function textToTable(text) {
  const rows = lines(text).slice(0, 13).map((l) => parts(l).slice(0, 8).map((c) => cut(c, 80)))
  const n = Math.max(0, ...rows.map((r) => r.length))
  const full = rows.map((r) => [...r, ...Array(n - r.length).fill('')])
  return { header: full[0] || [], rows: full.slice(1) }
}
