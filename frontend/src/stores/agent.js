import { appMode, rememberArtifacts } from './appMode.js'
import { memoryModeField } from './memorymode.js'
import { approvalBody } from '../services/approvalcard.js'
/**
 * agent.js — Modo agente del chat: lanza /api/agent/jobs, sondea sus eventos y expone el estado.
 *
 * El agente puede leer y escribir archivos, buscar y mantener un plan. Cada herramienta
 * aparece como un paso; las escrituras piden aprobación en línea (permisos «ask»).
 */
import { playSound } from '../services/sound.js'
import { shouldSoundDone, THRESHOLD_MS } from '../services/soundmap.js'
import { createSignal } from 'solid-js'
import { emptyRun, applyEvents, finishPlan } from '../services/agentRun.js'
import { clientLog } from '../services/clientlog.js'
import { acknowledgeNotes, bindNotes } from '../services/liveNotes.js'
import { boostLevel } from '../services/powerBoost.js'
import { forcedModel } from './activeModel.js'
import { activeConvId } from './activeConv.js'

const KEY = 'andromeda_agent_mode'
const load = () => { try { return localStorage.getItem(KEY) === '1' } catch { return false } }
export const [agentMode, setAgentModeSignal] = createSignal(load())
export function setAgentMode(v) {
  setAgentModeSignal(!!v)
  try { localStorage.setItem(KEY, v ? '1' : '0') } catch { /* sin almacenamiento: solo dura la sesión */ }
}

// Modo «Andromeda Code»: carpeta registrada, perfil de herramientas y permisos. Solo ajustes de preferencia por viewer.
const CODE_KEY = 'andromeda_code_cfg'
const loadCode = () => {
  try { const v = JSON.parse(localStorage.getItem(CODE_KEY) || '{}'); return { on: !!v.on, folderId: String(v.folderId || ''), profile: String(v.profile || ''), permission: String(v.permission || 'ask'), projectMcp: !!v.projectMcp, ...(v.envProfile ? { envProfile: String(v.envProfile) } : {}) } }
  catch { return { on: false, folderId: '', profile: '', permission: 'ask', projectMcp: false } }
}
export const [codeCfg, setCodeCfgSignal] = createSignal(loadCode())
export function setCodeCfg(patch) {
  const next = { ...codeCfg(), ...patch }
  setCodeCfgSignal(next)
  try { localStorage.setItem(CODE_KEY, JSON.stringify(next)) } catch { /* solo dura la sesión */ }
}

// 16-dic: un estado de ejecución POR CONVERSACIÓN. Antes había uno global y una tarea nueva en otro chat cancelaba (en la interfaz) la que
// seguía generando, y su respuesta acababa pintada en la conversación equivocada. `agentRun()` devuelve el de la conversación abierta.
const EMPTY = emptyRun()
const [runs, setRuns] = createSignal({})
let lastKey = null
const keyOf = (convId) => String(convId || 'agent')
const activeKey = () => (activeConvId() ? keyOf(activeConvId()) : lastKey)
export function agentRunFor(convId) { return runs()[keyOf(convId)] || EMPTY }
export function agentRun() { const k = activeKey(); return (k && runs()[k]) || EMPTY }
/** Fija el estado de la conversación abierta (o de `convId`). */
export function setAgentRun(v, convId = null) {
  const k = convId != null ? keyOf(convId) : activeKey()
  if (!k) return
  setRuns({ ...runs(), [k]: v })
}
export function clearFinishedAgent(convId) {
  if (!isConvRunning(convId)) setAgentRun(EMPTY, convId)
}

const ACTIVE = new Set(['starting', 'running', 'waiting_approval'])
/** ¿Hay una tarea del agente en marcha en esa conversación? */
export function isConvRunning(convId) { return ACTIVE.has(agentRunFor(convId).status) }
/** Conversaciones con una tarea en marcha (para marcarlas en la lista). */
export function runningConvs() { return Object.entries(runs()).filter(([, r]) => ACTIVE.has(r.status)).map(([k]) => k) }
const JSON_HDR = { 'Content-Type': 'application/json' }

// ── Contexto por ejecución (AME-002) ──────────────────────────────────────────────────────────────────────────
// Cada runAgent crea el suyo: AbortController (corta fetch y espera), generación (descarta lo que llega tarde),
// espera cancelable que SIEMPRE resuelve y cursor propio. Nada de timer/cancelled globales.
let gen = 0
const currents = new Map()                 // conversación → contexto de su ejecución vigente

export const POLL = { baseMs: 1000, capMs: 15000, maxFails: 25, requestMs: 30000, cancelMs: 5000, approveMs: 15000,
  waitMs: 2000, maxWaiting: 2 }   // sin novedades, la respuesta espera en el servidor; con más de dos chats a la vez no, para no ocupar las conexiones
const TERMINAL_HTTP = new Set([401, 403, 404, 410])

function newCtx(key, jobId = null) {
  const ctx = { id: ++gen, key, ac: new AbortController(), jobId, cancelled: false, superseded: false, timer: null, wakeFn: null, cursor: 0 }
  /** Espera `ms`; resuelve al vencer, al despertar (wake) o al abortar. Nunca queda colgada. */
  ctx.sleep = (ms) => new Promise((resolve) => {
    if (ctx.ac.signal.aborted) return resolve()
    const done = () => { clearTimeout(ctx.timer); ctx.timer = null; ctx.wakeFn = null; ctx.ac.signal.removeEventListener('abort', done); resolve() }
    ctx.wakeFn = done
    ctx.timer = setTimeout(done, ms)
    ctx.ac.signal.addEventListener('abort', done, { once: true })
  })
  ctx.wake = () => { ctx.wakeFn?.() }
  ctx.alive = () => currents.get(ctx.key) === ctx && !ctx.cancelled && !ctx.superseded
  return ctx
}

/** Retardo de reintento: exponencial desde baseMs, acotado por capMs, con jitter ±25 % (rnd inyectable en pruebas). */
export function backoffMs(fails, rnd = Math.random) {
  const raw = Math.min(POLL.capMs, POLL.baseMs * 2 ** Math.max(0, fails - 1))
  return Math.round(raw * (0.75 + rnd() * 0.5))
}

/** fetch con plazo propio además de la señal de la ejecución. */
async function timedFetch(url, init, signal, ms) {
  const ac = new AbortController()
  const abort = () => ac.abort()
  if (signal) { if (signal.aborted) ac.abort(); else signal.addEventListener('abort', abort, { once: true }) }
  const t = setTimeout(abort, ms)
  try { return await fetch(url, { ...init, signal: ac.signal }) }
  finally { clearTimeout(t); signal?.removeEventListener('abort', abort) }
}

const httpReason = (r, body) => body?.detail?.error || (typeof body?.detail === 'string' ? body.detail : '') || body?.error || body?.reason || `HTTP ${r.status}`

/**
 * Ejecuta un trabajo hasta que termina. Devuelve { text, status, steps, error }.
 * `onStep` se llama con cada actualización del estado.
 */
export async function runAgent({ attach = '', messages, model, convId, incognito = false, responseStyle = null, styleCustom = null, extra = {}, onRefresh = () => {}, install_preflight = false,
  requestContext = { app_mode: appMode(), power: boostLevel(model) || undefined, model_auto: !forcedModel() || undefined, ...memoryModeField() } }) {
  const key = keyOf(convId)
  const prev = currents.get(key)
  if (prev) { prev.superseded = true; prev.ac.abort() }                // solo sustituye a la de la MISMA conversación; las de otros chats siguen
  const ctx = newCtx(key)
  currents.set(key, ctx)
  if (!key.startsWith('artifact:')) lastKey = key
  const mine = () => runs()[key] || EMPTY                              // estado de ESTA conversación (aunque no sea la abierta)
  const set = (v) => { if (currents.get(key) === ctx) setAgentRun(v, key) }   // lo obsoleto nunca pisa el estado de la ejecución vigente
  const fail = (error, status = 'error') => { set({ ...mine(), status, error }); return { text: '', status, steps: [], error } }
  set({ ...emptyRun(), status: 'starting', pendingKey:'launch-'+ctx.id, startedAt:Date.now() })
  let start
  if (attach) start = { job_id: attach }                               // la tarea ya existe en el servidor: solo se vuelve a seguir
  else try {
    const r = await timedFetch('/api/agent/jobs', { method: 'POST', headers: JSON_HDR,
      body: JSON.stringify({ messages, model, mode: 'act', conv_id: convId, incognito, response_style: responseStyle, style_custom: styleCustom, ...requestContext, ...(install_preflight ? { install_preflight: true } : {}), ...extra }) }, ctx.ac.signal, POLL.requestMs)
    start = await r.json().catch(() => ({}))
    if (r.status === 409 && start.error_key === 'err.folder_busy') {   // ACC-03: otra tarea escribe en esta carpeta → aviso con «esperar» o «worktree»
      set({ ...mine(), status: 'folder_busy', error: null })
      return { text: '', status: 'folder_busy', steps: [], error: null, busy: start }
    }
    if (!r.ok) return fail(start.detail?.error || (typeof start.detail === 'string' ? start.detail : '') || start.error || `HTTP ${r.status}`)
  } catch (e) {
    if (ctx.cancelled || ctx.superseded) return fail(null, 'cancelled')
    return fail(String(e?.message || 'network'))
  }
  const jobId = start.job_id
  ctx.jobId = jobId
  if (!ctx.alive()) {                                                  // se canceló mientras se lanzaba: el trabajo remoto ya existe, hay que pararlo
    remoteCancel(jobId)
    return fail(null, 'cancelled')
  }
  clientLog('agente: trabajo lanzado', '', { job: jobId, model, convId, tool_mode: start.tool_mode, project: extra?.project_id || null })
  bindNotes(mine().pendingKey,jobId)
  set({ ...mine(), jobId, status: 'running', toolMode: start.tool_mode })
  let finalPoll = null
  let termError = null
  let fails = 0
  const t0 = performance.now()
  let waitSince = 0
  let quiet = false
  while (ctx.alive()) {
    let p = null
    let httpStatus = 0
    try {
      const r = await timedFetch(`/api/agent/jobs/${encodeURIComponent(jobId)}?after=${ctx.cursor}${quiet && currents.size <= POLL.maxWaiting ? `&wait=${POLL.waitMs}` : ''}`, {}, ctx.ac.signal, POLL.requestMs)
      httpStatus = r.status
      p = r.ok ? await r.json().catch(() => null) : null
      if (!r.ok && TERMINAL_HTTP.has(r.status)) { termError = httpReason(r, await r.json().catch(() => null)); break }
    } catch { p = null }
    if (!ctx.alive()) break                                            // respuesta tardía de una ejecución cancelada/sustituida: se descarta
    if (!p || typeof p !== 'object' || typeof p.status !== 'string' || !Array.isArray(p.events ?? [])) {
      fails++
      if (fails >= POLL.maxFails) { termError = httpStatus ? `HTTP ${httpStatus}` : 'network'; break }
      await ctx.sleep(backoffMs(fails))
      continue
    }
    fails = 0
    quiet = p.status === 'running' && !(p.events || []).length
    if (typeof p.next === 'number' && p.next >= ctx.cursor) ctx.cursor = p.next
    const before = mine().steps.length
    const received = (p.events || []).filter(e=>e.type==='context_received').flatMap(e=>e.ids||[])
    if(received.length)acknowledgeNotes(jobId,received)
    set({ ...applyEvents(mine(), p.events || [], p.next), status: p.status,
      received: [...(mine().received||[]), ...received].slice(-96) })
    if (p.status !== 'waiting_approval' && mine().approvals.some(a => a.state === 'expired')) set({ ...mine(), approvals: mine().approvals.filter(a => a.state !== 'expired') })
    if (mine().steps.slice(before).some(s => s.kind === 'write')) onRefresh()
    // SND-04: aprobación pendiente → sonido si la ventana no tiene el foco o tras 4 s esperando (una vez por trabajo)
    if (p.status === 'waiting_approval') {
      waitSince = waitSince || performance.now()
      const focused = typeof document === 'undefined' || document.hasFocus()
      if (!focused || performance.now() - waitSince > THRESHOLD_MS.approval) playSound('approval_needed', { op: 'approval:' + jobId + ':' + (mine().approvals?.[0]?.id || 'x') })
    } else waitSince = 0
    if (!['running', 'waiting_approval'].includes(p.status)) { finalPoll = p; break }
    await ctx.sleep(p.status === 'waiting_approval' ? 400 : 140)       // sondeo corto: el texto aparece al ritmo en que se genera
  }
  const run = mine()
  const status = finalPoll?.status || (ctx.cancelled ? 'cancelled' : 'error')
  const error = finalPoll?.error || termError || null
  if (ctx.superseded) return { text: '', status: 'cancelled', steps: run.steps, error: null }
  rememberArtifacts((run.outputs || []).map(o => o.path).filter(Boolean), requestContext.app_mode || appMode())     // los archivos creados en Code son artefactos de Code
  set({ ...(status === 'done' ? finishPlan(run) : run), status, error })
  clientLog('agente: trabajo terminado', error || '', { job: jobId, status, pasos: run.steps.length, chars: (finalPoll?.result?.text || run.text || '').length }, status === 'error' ? 'error' : 'info')
  onRefresh()
  // SND-04: terminado (> 15 s o sin foco) o fallido; cancelado por el usuario no suena
  const focusedEnd = typeof document === 'undefined' || document.hasFocus()
  if (status === 'error') playSound('error', { op: 'agent-err:' + jobId })
  else if (status !== 'cancelled' && shouldSoundDone('agent', performance.now() - t0, focusedEnd)) playSound('task_done', { op: 'agent:' + jobId })
  if (currents.get(key) === ctx) currents.delete(key)
  return { elapsed: Date.now()-run.startedAt, text: finalPoll?.result?.text || run.text || '', status, steps: run.steps, claims: run.claims || [], outputs: run.outputs || [], subagents: run.subagents || [], team: run.team || [], skill: start.skill || null, stop: run.stop || null, error, checkpoint: start.checkpoint ?? null, intent: run.intent || null, context: run.context || null, trace: run.trace || [] }
}

// ── Aprobaciones (AME-003) ────────────────────────────────────────────────────────────────────────────────────
// Estados de cada tarjeta: pending → sending → (éxito: se cierra) | expired (409/404: refresca y muestra motivo) | error (reintentable).
const inflight = new Set()
const runAt = (key) => runs()[key] || EMPTY
const patchApproval = (key, id, patch) => setAgentRun({ ...runAt(key), approvals: runAt(key).approvals.map(a => (a.id === id ? { ...a, ...patch } : a)) }, key)

/** `choice`: 'once' | 'session' | 'deny' (o true/false por compatibilidad). `note`: motivo al denegar (vuelve al modelo).
 *  Devuelve { ok, state, reason? }; la tarjeta solo se cierra si el servidor aceptó la decisión. */
export async function approveStep(id, choice, note = '', convId = null) {
  const key = convId ?? activeKey()                                              // la conversación de la tarjeta, aunque luego se cambie de chat
  const run = runAt(key)
  if (!run.jobId) return { ok: false, state: 'error', reason: 'no_job' }
  const card = run.approvals.find(a => a.id === id)
  if (!card) return { ok: false, state: 'gone' }
  const fk = run.jobId + ':' + id
  if (inflight.has(fk) || card.state === 'sending') return { ok: false, state: 'sending' }       // sin dobles clics
  inflight.add(fk)
  patchApproval(key, id, { state: 'sending', error: null })
  const jobId = run.jobId
  const ctx = currents.get(key)
  try {
    const r = await timedFetch(`/api/agent/jobs/${encodeURIComponent(jobId)}/approve`, { method: 'POST', headers: JSON_HDR,
      body: JSON.stringify(approvalBody(id, choice === true ? 'once' : choice === false ? 'deny' : choice, note)) }, null, POLL.approveMs)
    const body = await r.json().catch(() => null)
    if (runAt(key).jobId !== jobId) return { ok: false, state: 'stale' }                           // la ejecución cambió mientras tanto
    if (r.ok && body?.success !== false) {
      setAgentRun({ ...runAt(key), approvals: runAt(key).approvals.filter(a => a.id !== id) }, key)
      ctx?.wake()
      return { ok: true, state: 'accepted' }
    }
    const reason = httpReason(r, body)
    if (r.status === 409 || r.status === 404) {                                                    // caducada / ya resuelta: se refresca el estado real y se enseña el motivo
      patchApproval(key, id, { state: 'expired', error: reason })
      ctx?.wake()
      return { ok: false, state: 'expired', reason }
    }
    patchApproval(key, id, { state: 'error', error: reason })
    return { ok: false, state: 'error', reason }
  } catch (e) {
    if (runAt(key).jobId === jobId) patchApproval(key, id, { state: 'error', error: String(e?.name === 'AbortError' ? 'timeout' : (e?.message || 'network')) })
    return { ok: false, state: 'error', reason: 'network' }
  } finally { inflight.delete(fk) }
}

/** Tarea de `convId` que esta ventana dejó de seguir (recarga, cierre de la ventana): la que está en marcha o, si la última pregunta
 *  se quedó sin respuesta (`since`, en ms), la que terminó después. null si no hay ninguna. */
export async function orphanJob(convId, since = 0) {
  if (!convId || currents.has(keyOf(convId))) return null
  try {
    const r = await timedFetch('/api/agent/jobs', {}, null, POLL.approveMs)
    const mine = ((await r.json()).jobs || []).filter(j => j.conv === keyOf(convId))
    const live = mine.find(j => ['running', 'waiting_approval'].includes(j.status))
    if (live || !since) return live || null
    const done = mine.find(j => j.status === 'done' && j.created * 1000 >= since - 2000)
    return done && (await timedFetch(`/api/agent/jobs/${encodeURIComponent(done.id)}?after=1000000`, {}, null, POLL.approveMs)).ok ? done : null   // tras reiniciar solo queda el resumen
  } catch { return null }
}

function remoteCancel(jobId) {
  if (!jobId) return Promise.resolve(false)
  return timedFetch(`/api/agent/jobs/${encodeURIComponent(jobId)}/cancel`, { method: 'POST' }, null, POLL.cancelMs).then(r => r.ok, () => false)   // ya terminó o sin red: no importa
}

/** La cancelación local es inmediata y definitiva (despierta la espera, aborta el fetch en vuelo); la remota es best-effort. */
export async function cancelAgent(convId = null) {
  const key = convId != null ? keyOf(convId) : activeKey()
  const ctx = key ? currents.get(key) : null
  const jobId = ctx?.jobId || (key ? (runs()[key] || EMPTY).jobId : null)
  if (ctx) { ctx.cancelled = true; ctx.ac.abort() }
  return remoteCancel(jobId)
}
