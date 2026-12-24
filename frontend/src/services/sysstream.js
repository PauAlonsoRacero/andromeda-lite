/**
 * sysstream.js — flujo de muestras del sistema (SSE por fetch, con anillo de 300 muestras).
 * Las funciones puras (anillo, series, formato, estado) se prueban en test/sysstream.test.mjs.
 * Solo mide mientras hay un panel abierto: openStream() devuelve un cierre que aborta la conexión.
 */
export const RING_MAX = 300

export function pushRing(ring, s, max = RING_MAX) {
  const next = ring.length >= max ? ring.slice(ring.length - max + 1) : ring.slice()
  next.push(s)
  return next
}

/** Valores de una serie; null donde no hay dato (el gráfico corta la línea en vez de inventar un 0). */
export function series(ring, pick) {
  return ring.map((s) => {
    try { const v = pick(s); return typeof v === 'number' && Number.isFinite(v) ? v : null } catch { return null }
  })
}

/** Divide un búfer SSE en eventos `data:` completos; devuelve lo que quede sin terminar. */
export function parseEvents(buffer) {
  const parts = buffer.split('\n\n')
  const rest = parts.pop()
  const events = []
  for (const p of parts) {
    const data = p.split('\n').filter((l) => l.startsWith('data:')).map((l) => l.slice(5).trim()).join('\n')
    if (!data) continue
    try { events.push(JSON.parse(data)) } catch { /* línea corrupta: se descarta */ }
  }
  return { events, rest }
}

export function fmtBytes(n) {
  if (n == null || !Number.isFinite(n)) return '—'
  const u = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0, v = Math.abs(n)
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++ }
  return `${v >= 100 || i === 0 ? Math.round(v) : v.toFixed(1)} ${u[i]}`
}
export const fmtRate = (n) => (n == null ? '—' : `${fmtBytes(n)}/s`)

/** Estado del punto del icono: verde = Ollama con modelo cargado, ámbar = sin modelo o con avisos, rojo = sin Ollama. */
export function statusOf(ollama, alerts = []) {
  if (!ollama || !ollama.reachable) return 'red'
  if ((ollama.models || []).length === 0) return 'amber'
  return (alerts || []).some((a) => a.severity === 'warn') ? 'amber' : 'green'
}

/** Máximo de la escala: 0–100 fijo para porcentajes; para tasas, el siguiente "número redondo" sobre el máximo visto. */
export function niceMax(values) {
  const m = Math.max(0, ...values.filter((v) => v != null))
  if (m <= 0) return 1024
  const p = Math.pow(2, Math.ceil(Math.log2(m)))
  return Math.max(1024, p)
}

/** Conecta con /api/system/stream. Reintenta con espera creciente (1→8 s). Devuelve stop(). */
export function openStream({ interval = 1, extPort = null, onSample, onState, fetchImpl } = {}) {
  const f = fetchImpl || ((...a) => fetch(...a))
  let stopped = false, ctl = null, delay = 1000
  async function run() {
    while (!stopped) {
      ctl = new AbortController()
      try {
        const q = new URLSearchParams({ interval: String(interval) })
        if (extPort) q.set('ext_port', String(extPort))
        const r = await f(`/api/system/stream?${q}`, { signal: ctl.signal, headers: { Accept: 'text/event-stream' } })
        if (!r.ok || !r.body) throw new Error(String(r.status))
        onState?.('live'); delay = 1000
        const rd = r.body.getReader(), dec = new TextDecoder()
        let buf = ''
        for (;;) {
          const { value, done } = await rd.read()
          if (done) break
          buf += dec.decode(value, { stream: true })
          const { events, rest } = parseEvents(buf)
          buf = rest
          events.forEach((e) => onSample?.(e))
        }
      } catch { /* abort o corte: se reintenta salvo si se pidió parar */ }
      if (stopped) return
      onState?.('retry')
      await new Promise((ok) => setTimeout(ok, delay))
      delay = Math.min(8000, delay * 2)
    }
  }
  run()
  return () => { stopped = true; try { ctl?.abort() } catch { /* ya cerrado */ } }
}
