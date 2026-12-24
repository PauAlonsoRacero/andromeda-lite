/**
 * pulls.js — Almacén GLOBAL de descargas de modelos (MOD-01).
 *
 * Vive fuera de los componentes: si cambias de pestaña y vuelves, la descarga sigue y su progreso se ve igual.
 * - Un único sondeo SECUENCIAL a GET /api/models/pulls mientras haya descargas activas (AME-032): la siguiente petición
 *   no sale hasta que la anterior termina, con AbortController, backoff con jitter ante fallos y parada solo cuando
 *   no queda ninguna descarga activa o el error es terminal (401/403/404). Ninguna pantalla hace su propio sondeo.
 * - Sin duplicados: pedir un modelo que ya baja devuelve esa misma descarga (también lo garantiza el servidor).
 * - Reintentos limitados: tras MAX_RETRIES fallos seguidos del mismo modelo, `startPull` no vuelve a lanzarlo.
 * - Velocidad y tiempo restante vienen del servidor (speed_bps, eta_s); errores como clave traducible (error_key).
 */
import { playSound } from '../services/sound.js'
import { createSignal } from 'solid-js'
import axios from 'axios'

export const MAX_RETRIES = 3
export const POLL = { ms: 1000, capMs: 15000, maxFails: 25, waitMs: 2 * 3600 * 1000 }
const TERMINAL = new Set(['done', 'error', 'cancelled'])
const TERMINAL_HTTP = new Set([401, 403, 404])

const [pulls, setPulls] = createSignal({})          // modelo → trabajo (el más reciente)
export { pulls }
const fallos = {}                                     // modelo → fallos seguidos
const esperas = {}                                    // modelo → [resolve]
const contados = new Set()                            // ids de descargas fallidas ya contadas
let bucle = null                                      // { ac, wake } del sondeo secuencial vigente
let enVuelo = null                                    // refresh en curso (una sola petición a la vez)

function aplicar(lista) {
  const nuevo = { ...pulls() }
  for (const j of lista) {
    const prev = nuevo[j.model]
    if (prev && prev.id === j.id && TERMINAL.has(prev.status) && !TERMINAL.has(j.status)) continue   // una respuesta vieja nunca revierte un estado final
    if (prev && prev.id === j.id && !TERMINAL.has(prev.status) && !TERMINAL.has(j.status) && typeof prev.pct === 'number' && typeof j.pct === 'number' && j.pct < prev.pct && j.status === prev.status) continue   // ni el progreso hacia atrás
    if (!prev || prev.id === j.id || (j.started || 0) >= (prev.started || 0)) nuevo[j.model] = j
  }
  const antes = pulls()
  setPulls(nuevo)
  for (const [m, j] of Object.entries(nuevo)) {
    const venia = antes[m] && antes[m].id === j.id && !TERMINAL.has(antes[m].status)     // solo al TERMINAR ahora, no lo antiguo
    if (TERMINAL.has(j.status) && esperas[m]) { esperas[m].forEach(r => r(j.status)); delete esperas[m] }
    if (j.status === 'done') { fallos[m] = 0; if (venia) playSound('success', { op: 'pull:' + j.id }) }         // SND-04: descarga terminada
    if (j.status === 'error' && !contados.has(j.id)) { contados.add(j.id); fallos[m] = (fallos[m] || 0) + 1; if (venia) playSound('error', { op: 'pull:' + j.id }) }
  }
}

let ultimoError = null                                // { terminal } del último refresh fallido (null si fue bien)

/** Una sola petición a la vez: llamadas concurrentes comparten la misma promesa. */
export function refresh(signal) {
  if (enVuelo) return enVuelo
  enVuelo = (async () => {
    try {
      const d = (await axios.get('/api/models/pulls', signal ? { signal } : undefined)).data
      ultimoError = null
      aplicar(Array.isArray(d?.pulls) ? d.pulls : [])
      if (!d?.active) parar()
      return d
    } catch (e) {                                      // backend ocupado un instante: el bucle reintenta con backoff
      if (signal?.aborted) return null
      ultimoError = { terminal: TERMINAL_HTTP.has(e?.response?.status) }
      return null
    } finally { enVuelo = null }
  })()
  return enVuelo
}

export const backoffMs = (fails, rnd = Math.random) => Math.round(Math.min(POLL.capMs, POLL.ms * 2 ** Math.max(0, fails - 1)) * (0.75 + rnd() * 0.5))

function resolverEsperas(estado) { for (const m of Object.keys(esperas)) { esperas[m].forEach(r => r(estado)); delete esperas[m] } }

function parar() { if (bucle) { bucle.ac.abort(); bucle.wake?.(); bucle = null } }
function sondear() {
  if (bucle) return
  const me = { ac: new AbortController(), wake: null }
  bucle = me
  ;(async () => {
    let fails = 0
    while (bucle === me && !me.ac.signal.aborted) {
      const d = await refresh(me.ac.signal)
      if (bucle !== me) return
      if (d) fails = 0
      else if (ultimoError?.terminal) { parar(); resolverEsperas('error'); return }
      else if (++fails >= POLL.maxFails) { parar(); resolverEsperas('error'); return }
      if (d && !d.active) return                       // refresh ya llamó a parar()
      await new Promise((res) => {
        const t = setTimeout(res, d ? POLL.ms : backoffMs(fails))
        me.wake = () => { clearTimeout(t); res() }
      })
    }
  })()
}

/** Estado de un modelo (o undefined). */
export const pullOf = (model) => pulls()[model]
export const isActive = (model) => { const j = pulls()[model]; return !!j && !TERMINAL.has(j.status) }
export const retriesLeft = (model) => Math.max(0, MAX_RETRIES - (fallos[model] || 0))

/** Lanza (o reutiliza) la descarga de `model`. Devuelve el trabajo o lanza un Error con `key` traducible. */
export async function startPull(model) {
  if (isActive(model)) { sondear(); return pulls()[model] }
  if ((fallos[model] || 0) >= MAX_RETRIES) { const e = new Error('too many retries'); e.key = 'err.pull_too_many_retries'; throw e }
  const d = (await axios.post('/api/models/pull', { model_name: model })).data
  aplicar([d.job])
  sondear()
  return d.job
}

export async function cancelPull(model) {
  const j = pulls()[model]
  if (!j || TERMINAL.has(j.status)) return false
  await axios.post(`/api/models/pull/${encodeURIComponent(j.id)}/cancel`)
  await refresh()
  return true
}

/** Promesa que se resuelve con 'done' | 'error' | 'cancelled' (o 'timeout' | 'aborted' por plazo/señal) cuando termina la descarga de `model`. */
export function waitPull(model, { signal, timeoutMs = POLL.waitMs } = {}) {
  const j = pulls()[model]
  if (j && TERMINAL.has(j.status)) return Promise.resolve(j.status)
  if (signal?.aborted) return Promise.resolve('aborted')
  sondear()
  return new Promise((resolve) => {
    let t = null
    const fin = (v) => {
      clearTimeout(t); signal?.removeEventListener('abort', onAbort)
      if (esperas[model]) { esperas[model] = esperas[model].filter(x => x !== fin); if (!esperas[model].length) delete esperas[model] }
      resolve(v)
    }
    const onAbort = () => fin('aborted')
    signal?.addEventListener('abort', onAbort, { once: true })
    if (timeoutMs > 0) t = setTimeout(() => fin('timeout'), timeoutMs)
    ;(esperas[model] ||= []).push(fin)
  })
}

/** Texto corto «12,3 MB/s · 2 min» para la interfaz. */
export function speedText(j) {
  if (!j || !j.speed_bps) return ''
  const mbs = (j.speed_bps / 2 ** 20).toFixed(1)
  const eta = j.eta_s == null ? '' : j.eta_s < 90 ? ` · ${Math.round(j.eta_s)} s` : ` · ${Math.round(j.eta_s / 60)} min`
  return `${mbs} MB/s${eta}`
}

// Al cargar la app se recuperan las descargas que siguen en curso (p. ej. tras recargar la ventana).
if (typeof window !== 'undefined') refresh().then(d => { if (d?.active) sondear() })
