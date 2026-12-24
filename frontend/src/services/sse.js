import { appMode } from '../stores/appMode.js'
import { memoryModeField } from '../stores/memorymode.js'
import { session } from '../stores/auth.js'
/**
 * sse.js — Cliente SSE de Andromeda.
 *
 * Por qué fetch + ReadableStream y no EventSource:
 *   - EventSource no soporta POST (solo GET)
 *   - EventSource no permite headers personalizados
 *   - fetch + ReadableStream da control total sobre el stream
 *
 * Protocolo SSE del backend:
 *   data: {"chunk_id":"...","content":"token","is_final":false}\n\n
 *   data: {"chunk_id":"...","content":"...","is_final":true,"metadata":{...}}\n\n
 *   data: [DONE]\n\n
 */
import { t } from '../stores/i18n.js'
import { temperature as chosenTemperature } from '../stores/settings.js'
import { emptyState as emptyRun, reduce as reduceRun } from './activity.js'


/**
 * Abre un stream SSE al backend de Andromeda.
 *
 * @param {object} params
 * @param {string} params.prompt         — Texto del usuario
 * @param {string} params.strategy       — Estrategia (default: 'auto')
 * @param {string[]} params.specialists  — Especialistas forzados (default: [])
 * @param {number} params.temperature    — Temperatura (default: la del modelo)
 * @param {number} params.maxTokens      — Max tokens (default: lo que cabe)
 * @param {function} params.onToken      — Callback(token, specialistId) por cada chunk
 * @param {function} params.onComplete   — Callback(metadata) al finalizar
 * @param {function} params.onError      — Callback(error) en caso de error
 *
 * @returns {function} cancel — llama a cancel() para abortar el stream
 */
/**
 * Reparte el texto recibido fotograma a fotograma.
 *
 * Llega a bloques (cada consulta trae todo lo generado desde la anterior); si se
 * pintara tal cual, el texto aparecería a saltos. Aquí se revela poco a poco, y
 * la velocidad se adapta a lo pendiente: con mucho acumulado acelera, para no
 * quedarse nunca más de ~0,3 s por detrás de lo que ya ha generado el modelo.
 */
/**
 * Caracteres a revelar en este fotograma. Depende del TIEMPO, no del nº de fotogramas: a 144 Hz el texto
 * no sale 2,4 veces más rápido que a 60 Hz. Mínimo 120 car/s; con acumulado, drena todo en ~300 ms.
 */
export function smoothStep(queueLen, dtMs, maxPerFrame = Infinity) {
  const dt = Math.min(50, Math.max(1, dtMs))
  return Math.min(queueLen, maxPerFrame, Math.max(1, Math.ceil(Math.max(120 * dt / 1000, queueLen * dt / 300))))
}

const _reduced = () => { try { return !!globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches } catch { return false } }
const _hidden = () => { try { return !!globalThis.document?.hidden } catch { return false } }

/**
 * P61: buffer RECIBIDO (queue) separado del texto VISIBLE (lo ya emitido). Agrupa por requestAnimationFrame con un tope de
 * caracteres por fotograma (`maxPerFrame`, ajustable). Sin animación cuando:
 *   · el usuario pide movimiento reducido → se muestra tal cual llega;
 *   · la pestaña/ventana está en segundo plano (rAF se pausa y el texto se quedaba parado) → se emite directo;
 *   · la respuesta ya terminó → `flush({ immediate: true })` vuelca todo de golpe (no se retrasa lo que ya está).
 */
export function createSmoother(emit, { raf = globalThis.requestAnimationFrame?.bind(globalThis), caf = globalThis.cancelAnimationFrame?.bind(globalThis),
  reducedMotion = _reduced, hidden = _hidden, maxPerFrame = 4000 } = {}) {
  // N41-010: cola de SEGMENTOS etiquetados (cada uno conserva su autor) y lista de waiters compartida:
  // dos flush a la vez resuelven los dos; cancel() resuelve a los que esperan y reinicia lastT/autor.
  let queue = []                       // [{ text, spec }]
  let lastSpec = null
  let handle = null
  let waiters = []
  let lastT = 0
  const length = () => queue.reduce((n, s) => n + s.text.length, 0)
  const settle = () => { const ws = waiters; waiters = []; for (const w of ws) w() }
  const stopRaf = () => { if (handle && caf) caf(handle); handle = null; lastT = 0 }
  const drainAll = () => {
    const q = queue; queue = []
    stopRaf()
    for (const s of q) if (s.text) emit?.(s.text, s.spec)
    settle()
  }
  // Toma n caracteres del frente de la cola sin mezclar autores (un emit por segmento).
  const take = (n) => {
    const out = []
    while (n > 0 && queue.length) {
      const seg = queue[0]
      let cut = Math.min(n, seg.text.length)
      // no partir un par sustituto UTF-16 (emoji, CJK ampliado) entre fotogramas
      if (cut < seg.text.length && /[\uD800-\uDBFF]/.test(seg.text[cut - 1])) cut += 1
      out.push({ text: seg.text.slice(0, cut), spec: seg.spec })
      if (cut >= seg.text.length) queue.shift(); else seg.text = seg.text.slice(cut)
      n -= cut
    }
    return out
  }
  const tick = (now) => {
    if (!queue.length) { handle = null; lastT = 0; settle(); return }
    if (hidden()) { drainAll(); return }
    const dt = lastT ? now - lastT : 16.7
    lastT = now || 0
    const n = smoothStep(length(), dt, maxPerFrame)
    for (const s of take(n)) emit?.(s.text, s.spec)
    handle = raf(tick)
  }
  return {
    push(text, specialist) {
      if (!text) return
      if (specialist) lastSpec = specialist
      const last = queue[queue.length - 1]
      if (last && last.spec === lastSpec) last.text += text
      else queue.push({ text, spec: lastSpec })
      if (!raf || reducedMotion() || hidden()) { drainAll(); return }
      if (!handle) handle = raf(tick)
    },
    flush({ immediate = true } = {}) {
      if (!queue.length && !handle) return Promise.resolve()
      if (immediate || !raf) { drainAll(); return Promise.resolve() }
      return new Promise(resolve => { waiters.push(resolve); if (!handle) handle = raf(tick) })
    },
    cancel() { stopRaf(); queue = []; lastSpec = null; settle() },
    pending: () => length(),
  }
}

/**
 * N41-009/012: parser SSE incremental (RFC: LF, CR y CRLF; CR al final de trozo se recuerda para no
 * duplicar el salto). Entrega el `data` de cada evento completo; comentarios y otros campos se ignoran.
 * Evento o línea mayores que `maxEventChars` → lanza (límite acotado, no crece sin tope).
 */
export const MAX_SSE_EVENT_CHARS = 4 * 1024 * 1024

export function createSseParser(onData, { maxEventChars = MAX_SSE_EVENT_CHARS } = {}) {
  let buf = '', parts = [], size = 0, skipLF = false
  const dispatch = () => { if (parts.length) { const d = parts.join('\n'); parts = []; size = 0; onData(d) } }
  const line = (l) => {
    if (l === '') { dispatch(); return }
    if (l[0] === ':') return
    const i = l.indexOf(':')
    if ((i < 0 ? l : l.slice(0, i)) !== 'data') return
    let v = i < 0 ? '' : l.slice(i + 1)
    if (v[0] === ' ') v = v.slice(1)
    size += v.length + 1
    if (size > maxEventChars) throw new Error('SSE event too large')
    parts.push(v)
  }
  return {
    push(text) {
      buf += text
      if (skipLF && buf.length) { if (buf[0] === '\n') buf = buf.slice(1); skipLF = false }
      let start = 0
      for (let i = 0; i < buf.length; i++) {
        const c = buf.charCodeAt(i)
        if (c !== 10 && c !== 13) continue
        line(buf.slice(start, i))
        if (c === 13) { if (buf.charCodeAt(i + 1) === 10) i++; else if (i + 1 === buf.length) skipLF = true }
        start = i + 1
      }
      buf = buf.slice(start)
      if (buf.length > maxEventChars) throw new Error('SSE line too large')
    },
    end() { if (buf) { line(buf); buf = '' } dispatch() },
  }
}

/**
 * N41-009: consume un ReadableStream SSE con UN terminal. Final válido → onComplete una vez; EOF o [DONE] sin
 * final → onError({incomplete:true}) (nunca completado); un callback que lanza se informa por onError (no se silencia).
 */
// UI7-STEPS: etiqueta de cada fase (la de «leyendo» lleva el número de fuentes)
function phaseLabel(phase, phrase, detail) {
  if (phase === 'queued') return t('chat.queued')
  if (phase === 'thinking' && phrase) return phrase
  if (phase === 'reading') return t(Number(detail) === 1 ? 'ui7.st_reading_one' : 'ui7.st_reading_n').replace('{n}', detail || '')
  return t('phase.' + phase)
}

export async function consumeSse(reader, { onToken, onComplete, onError, onPlaceholder, onThinking } = {}, { decoder = new TextDecoder(), maxEventChars } = {}) {
  let terminal = false, stop = false
  const fail = (err) => { if (terminal) return; terminal = true; stop = true; try { onError?.(err) } catch (e) { console.error('[sse] onError', e) } }
  const incomplete = () => fail({ message: t('err.no_connection'), incomplete: true })
  const handle = (data) => {
    if (stop) return
    if (data === '[DONE]') { stop = true; if (!terminal) incomplete(); return }
    let chunk
    try { chunk = JSON.parse(data) } catch { return }            // línea malformada: ignorar (sin callbacks dentro del try)
    if (!chunk || typeof chunk !== 'object') return
    if (chunk.is_final) {
      if (terminal) return
      terminal = true; stop = true
      try { onComplete?.(chunk.metadata || {}) } catch (e) { onError?.({ message: e?.message || t('err.generic') }) }
    } else if (chunk.metadata?.thinking_delta) {
      onThinking?.(chunk.metadata.thinking_delta)
    } else if (chunk.metadata?.stage === 'progress') {
      onToken?.('', chunk.specialist_id, 'progress', chunk.metadata)
    } else if (chunk.metadata?.phase) {
      onPlaceholder?.(phaseLabel(chunk.metadata.phase, null, chunk.metadata.detail), undefined, chunk.metadata.phase)
    } else if (chunk.metadata?.placeholder) {
      onPlaceholder?.(chunk.metadata.placeholder, chunk.metadata.power_level)
    } else if (chunk.content) {
      onToken?.(chunk.content, chunk.specialist_id, chunk.metadata?.stage || null)
    }
  }
  const parser = createSseParser(handle, maxEventChars ? { maxEventChars } : undefined)
  try {
    while (!stop) {
      const { done, value } = await reader.read()
      if (done) break
      parser.push(decoder.decode(value, { stream: true }))
    }
    if (!stop) { parser.push(decoder.decode()); parser.end() }  // vaciar decoder y última línea sin salto final
    if (!terminal) incomplete()
  } catch (e) {
    if (e?.name === 'AbortError') return
    fail({ message: e?.message || t('err.generic') })
  } finally {
    if (stop) { try { await reader.cancel?.() } catch { /* ya cerrado */ } }
  }
}

/** Sondeo del chat en escritorio con reintento acotado. `doFetch()` devuelve una Response. Reintenta (backoff) ante error de
 *  red, 408/429 y 5xx; con otros HTTP o tras agotar intentos lanza un Error con `.status`. AbortError se propaga sin reintentar.
 *  Devuelve el JSON, o null si se cancelo (isStopped). */
export const POLL_RETRY_DELAYS_MS = [300, 900]   // 3 intentos en total

export function esTransitorio(status) { return status === 408 || status === 429 || status >= 500 }

export async function pollWithRetry(doFetch, { sleep = (ms) => new Promise(r => setTimeout(r, ms)), delays = POLL_RETRY_DELAYS_MS, isStopped = () => false } = {}) {
  let last
  for (let i = 0; i <= delays.length; i++) {
    if (isStopped()) return null
    try {
      const r = await doFetch()
      if (r.ok) return await r.json()
      last = new Error(`HTTP ${r.status}`); last.status = r.status
      if (!esTransitorio(r.status)) throw last
    } catch (e) {
      if (e && e.name === 'AbortError') throw e
      if (e && e.status !== undefined && !esTransitorio(e.status)) throw e
      last = e
    }
    if (i < delays.length) await sleep(delays[i])
  }
  throw last
}

/** Cabeceras de la petición: el Bearer de la cuenta sale del store de sesión (localStorage O sessionStorage), no de una lectura a mano. */
export function authHeaders(getSession = () => { try { return session() } catch { return null } }) {
  const h = { 'Content-Type': 'application/json' }
  const saved = getSession()
  if (saved?.token) h['Authorization'] = `Bearer ${saved.token}`
  return h
}

/** Espera entre sondeos del chat de escritorio. Rápido mientras llegan datos (90 ms) y al esperar el 1.er token (100 ms los
 *  primeros 3 s: no añade TTFT); tras un rato SIN novedades se relaja (250 → 500 ms) y con la ventana oculta va a 1 s.
 *  `idleMs` = tiempo desde el último dato; `gotText` = ya hay texto. */
export function pollDelayMs({ gotText, idleMs, hidden = false }) {
  if (hidden) return 1000
  if (!gotText) return idleMs < 3000 ? 100 : idleMs < 20000 ? 250 : 500
  return idleMs < 5000 ? 90 : idleMs < 20000 ? 250 : 500
}

/** Reconexión de la rama web: solo si la conexión falló ANTES de recibir respuesta (la petición no llegó, no hay riesgo de duplicar
 *  el turno) y hasta 3 intentos en total. Devuelve la espera en ms o null. */
export const WEB_RETRY_DELAYS_MS = [500, 1500]
export function webRetryDelay(err, attempt, delays = WEB_RETRY_DELAYS_MS) {
  if (!(err instanceof TypeError)) return null
  return attempt < delays.length ? delays[attempt] : null
}

export function openStream({
  prompt,
  strategy = 'auto',
  specialists = [],
  temperature = chosenTemperature(),   // null = la que recomienda el fabricante de cada modelo
  maxTokens = null,                    // null = lo que cabe en la ventana del modelo (lo calcula el backend)
  parallel_policy = 'auto',
  max_parallel = null,
  specialist_levels = {},
  requestContext = { app_mode: appMode(), ...memoryModeField() },
  force_model = null,
  power_level = null,               // 15-dic: potencia del MISMO modelo forzado (aceptar «subir potencia»)
  project_id = null,
  project_name = null,
  project_instructions = null,
  response_style = null,
  style_custom = null,
  images = [],
  incognito = false,
  conversation_history = [],
  conversation_id = null,           // AND-84: id estable del chat para congelar el toolset por sesión
  onToken,
  onComplete,
  onError,
  onPlaceholder,
  onThinking,
  onActivity,
}) {
  const controller = new AbortController()

  // En el binario de escritorio (pywebview / WKWebView en macOS), fetch no
  // entrega el body de forma incremental: response.body.getReader() se queda
  // esperando y el chat nunca muestra tokens. En ese entorno pedimos la
  // respuesta completa de una vez (stream=false) y la mostramos al llegar.
  const isDesktop = /pywebview/i.test(navigator.userAgent)
    || (window.pywebview != null)
    || (window.__ANDROMEDA_DESKTOP__ === true)

  if (isDesktop) {
    // Escritorio: WKWebView no lee respuestas a trozos, así que el backend
    // genera en streaming y aquí se consulta el progreso cada ~100 ms. El
    // suavizador reparte el texto nuevo fotograma a fotograma para que se vea
    // escribirse de forma continua, no a saltos.
    let stopped = false
    let jobId = null
    const headers = authHeaders()
    const smoother = createSmoother(onToken)
    const sleep = (ms) => new Promise(r => setTimeout(r, ms))

    ;(async () => {
      try {
        onPlaceholder?.(t('phase.thinking'))
        const response = await fetch('/api/chat/jobs', {
          method: 'POST', headers, signal: controller.signal,
          body: JSON.stringify({
            prompt, strategy, specialists, temperature, max_tokens: maxTokens,
            stream: false, incognito, web_search: !incognito, parallel_policy,
            images, max_parallel, specialist_levels, force_model, power_level,
            project_id, project_name, project_instructions, response_style, style_custom, ...requestContext,
            // El historial se recibía como parámetro pero NO se enviaba: la IA
            // no recordaba nada de lo hablado en el mismo chat, así que un
            // "búscalo, por favor" no tenía a qué referirse.
            conversation_history,
            conversation_id: conversation_id || undefined,
          }),
        })
        if (!response.ok) {
          let err; try { err = await response.json() } catch { err = { message: `HTTP ${response.status}` } }
          onError?.(err); return
        }
        jobId = (await response.json()).job_id
        let offset = 0
        let thinkingOffset = 0
        let progressDone = null
        let lastPhase = null
        let cursor = 0                       // P58: cursor de eventos, independiente del offset de texto
        let run = emptyRun(jobId)
        let lastDataT = Date.now()           // último dato recibido: el sondeo se relaja si el modelo lleva rato sin producir
        while (!stopped) {
          // Fallo transitorio (red, 5xx, 408/429): hasta 3 intentos con backoff; `since`/`cursor` no avanzan hasta tener respuesta.
          const d = await pollWithRetry(() => fetch(`/api/chat/jobs/${jobId}?since=${offset}&cursor=${cursor}&thinking_since=${thinkingOffset}`, { headers, signal: controller.signal }), { sleep, isStopped: () => stopped })
          if (d === null) return
          if (d.snapshot) run = { ...emptyRun(jobId), ...d.snapshot, order: Object.keys(d.snapshot.tasks || {}) }
          if (d.delta || d.thinking_delta || d.events?.length) lastDataT = Date.now()
          if (d.thinking_delta) {
            onThinking?.(d.thinking_delta)
            thinkingOffset = d.thinking_offset
          }
          if (d.progress && d.progress.done !== progressDone) {
            progressDone = d.progress.done
            onToken?.('', null, 'progress', d.progress)
          }
          if (d.events?.length) { run = d.events.reduce(reduceRun, run); onActivity?.(run) }
          if (typeof d.cursor === 'number') cursor = d.cursor
          // UI7-STEPS: las fases que empezaron y acabaron entre dos sondeos (buscar → leer) también se ven como pasos
          if (offset === 0 && d.events?.length) for (const ev of d.events) {
            const ph = ev?.type === 'phase.changed' && ev.payload?.phase
            if (ph && ph !== lastPhase && ph !== d.phase && ph !== 'writing') { lastPhase = ph; onPlaceholder?.(phaseLabel(ph, null, null), undefined, ph) }
          }
          if (d.delta) {
            smoother.push(d.delta, d.specialist)
            offset = d.offset
          } else if (offset === 0 && d.phase !== lastPhase) {
            // Mientras no haya texto, la frase refleja lo que está pasando de verdad.
            lastPhase = d.phase
            onPlaceholder?.(phaseLabel(d.phase, d.phrase, d.detail), undefined, d.phase)
          }
          if (d.done) {
            await smoother.flush()
            fetch(`/api/chat/jobs/${jobId}/ack?offset=${offset}&cursor=${cursor}`, { method: 'POST', headers }).catch(() => {})   // final recibido
            jobId = null
            if (d.error && offset === 0) { onError?.(d.error); return }
            // P58: un error con texto parcial también se muestra (antes se perdía en silencio)
            onComplete?.({ ...(d.meta || {}), ...(d.error ? { partial_error: d.error.message || t('err.generic') } : {}) })
            return
          }
          // Adaptativo: rápido con datos, más lento tras un rato sin novedades (ver pollDelayMs).
          await sleep(pollDelayMs({ gotText: offset > 0, idleMs: Date.now() - lastDataT, hidden: _hidden() }))
        }
      } catch (e) {
        if (e.name !== 'AbortError') onError?.({ message: e.status !== undefined ? t('err.generic') : (e.message || t('err.no_connection')) })
      }
    })()
    return () => {
      stopped = true
      smoother.cancel()
      controller.abort()
      if (jobId) fetch(`/api/chat/jobs/${jobId}`, { method: 'DELETE', headers }).catch(() => {})
    }
  }

  // Lanzar la petición de forma async sin bloquear
  ;(async () => {
    try {
      // fetch no usa los defaults de axios: el Bearer de la cuenta se añade a mano (si no, 401 con auth activa).
      const headers = authHeaders()
      const body = JSON.stringify({
        prompt, strategy, specialists, temperature, max_tokens: maxTokens, stream: true, incognito, web_search: !incognito,
        parallel_policy, images, max_parallel, specialist_levels, force_model, power_level,
        project_id, project_name, project_instructions, response_style, style_custom, ...requestContext,
        conversation_history, conversation_id: conversation_id || undefined,
      })

      // Reconexión: si la conexión falla antes de obtener respuesta, se reintenta con backoff y se muestra «Reconectando…».
      let response
      for (let attempt = 0; ; attempt++) {
        try {
          response = await fetch('/api/chat', { method: 'POST', headers, body, signal: controller.signal })
          break
        } catch (e) {
          const wait = e?.name === 'AbortError' ? null : webRetryDelay(e, attempt)
          if (wait === null) throw e
          onPlaceholder?.(t('sm.retry'))
          await new Promise(r => setTimeout(r, wait))
          if (controller.signal.aborted) return
        }
      }

      // El backend retornó un error HTTP
      if (!response.ok) {
        let errorData
        try { errorData = await response.json() }
        catch { errorData = { message: `HTTP ${response.status}` } }
        onError?.(errorData)
        return
      }

      // Leer el stream de respuesta (N41-009: un único terminal; EOF sin final = incompleto)
      await consumeSse(response.body.getReader(), { onToken, onComplete, onError, onPlaceholder, onThinking })
    } catch (err) {
      // Ignorar errores de abort (el usuario canceló)
      if (err.name !== 'AbortError') {
        let msg = err?.message || t('err.generic')
        if (err instanceof TypeError && /fetch|load failed|network/i.test(msg)) msg = t('err.no_connection')
        onError?.({ message: msg })
      }
    }
  })()

  // Retornar función para cancelar el stream desde la UI
  return () => controller.abort()
}
