/** research.js — investigaciones que se siguen y se redirigen en directo. Sin DOM ni Solid: se prueba con `node --test`. */
import { readEvents } from '../artifacts/shared/generate.js'

const at = (id, path = '') => `/api/research/${encodeURIComponent(id)}${path}`
/** Una llamada; devuelve el JSON o lanza el motivo que da el servidor. */
export async function api(path, body, { method = body === undefined ? 'GET' : 'POST', fetchFn = fetch } = {}) {
  const r = await fetchFn(path, body === undefined ? { method } : { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  const d = await r.json().catch(() => ({}))
  if (!r.ok) throw Object.assign(new Error(typeof d.detail === 'string' ? d.detail : `HTTP ${r.status}`), { status: r.status })
  return d
}
export const recent = (o) => api('/api/research/recent', undefined, o)
export const start = (body, o) => api('/api/research/start', body, o)
export const steer = (id, body, o) => api(at(id, '/steer'), body, o)
export const cancel = (id, o) => api(at(id, '/cancel'), {}, o)
export const resume = (id, body, o) => api(at(id, '/resume'), body, o)
export const toDocument = (id, o) => api(at(id, '/document'), {}, o)
export const forget = (id, o) => api(at(id), undefined, { ...o, method: 'DELETE' })

/** Sigue una investigación hasta que acaba. Un corte de la conexión se reintenta: el servidor manda el estado entero cada vez. */
export async function follow(id, onView, { signal, fetchFn = fetch, wait = (ms) => new Promise((ok) => setTimeout(ok, ms)) } = {}) {
  let last = null
  for (let fails = 0; fails < 6 && !signal?.aborted;) {
    try {
      const r = await fetchFn(at(id, '/events'), { signal })
      if (r.status === 404 || r.status === 409) return null
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      for await (const v of readEvents(r.body)) { last = v; fails = 0; onView(v) }
      if (last && last.status !== 'running') return last
    } catch (e) { if (e.name === 'AbortError') return last }
    fails++
    await wait(400 * fails)
  }
  return last
}

/** «ine.es, https://www.boe.es/x  gob.es» → ['ine.es', 'boe.es', 'gob.es']. Lo que no parece un dominio se devuelve aparte. */
export function parseHosts(text) {
  const ok = [], bad = []
  for (const raw of String(text || '').split(/[\s,;]+/).filter(Boolean)) {
    const h = raw.toLowerCase().replace(/^[a-z]+:\/\//, '').replace(/[/?#:].*$/, '').replace(/^(\*\.|www\.)+/, '')
    if (/^[^\s.@]+(\.[^\s.@]+)+$/.test(h) && !/^[\d.]+$/.test(h)) { if (!ok.includes(h)) ok.push(h) } else bad.push(raw)
  }
  return { ok, bad }
}

/** El número de cada fuente en el informe: por orden de aparición, el mismo en todas sus citas. */
export function numbering(view) {
  const n = {}
  for (const s of view?.report?.sections || []) for (const p of s.paragraphs) for (const f of p) for (const r of f.cites) { const k = view.cites[r]?.source; if (k && !n[k]) n[k] = Object.keys(n).length + 1 }
  return n
}
/** Las citas de una frase, una por fuente y número: [{n, refs}]. */
export function chips(cites, view, num) {
  const out = []
  for (const r of cites) {
    const n = num[view.cites[r]?.source], prev = out.find((c) => c.n === n)
    if (prev) prev.refs.push(r)
    else if (n) out.push({ n, refs: [r] })
  }
  return out
}
/** Lo que se está haciendo, en una frase. */
export function stepLine(v, tr) {
  if (!v) return ''
  if (v.status !== 'running') return tr(`rs.st_${v.status}`, { n: v.sources.filter((s) => s.used).length })
  if (v.steers.some((s) => s.status === 'queued')) return tr('rs.st_steering')
  const now = v.tasks.find((t) => t.status === 'running')
  return v.phase === 'search' && now ? now.q : tr(`rs.ph_${v.phase}`)
}
/** El informe en texto, con sus citas y la lista de fuentes, para copiarlo. */
export function asText(v) {
  const num = numbering(v), src = Object.fromEntries(v.sources.map((s) => [s.id, s]))
  const line = (f) => { const c = chips(f.cites, v, num).map((x) => `[${x.n}]`).join(''), end = f.text.match(/[.!?。！？;:]*$/)[0]; return `${f.text.slice(0, f.text.length - end.length)}${c ? ` ${c}` : ''}${end}` }
  return [`# ${v.report.title}`, ...v.report.sections.flatMap((s) => [`## ${s.title}`, ...s.paragraphs.map((p) => p.map(line).join(' '))]),
    Object.entries(num).sort((a, b) => a[1] - b[1]).map(([k, n]) => `[${n}] ${src[k].title}${src[k].url ? ` — ${src[k].url}` : ''}`).join('\n')].join('\n\n')
}
