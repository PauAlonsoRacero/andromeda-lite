import { downloadBackup, restoreMemories } from '../services/backupFile.js'
import { isPrivate, savedOnly, privateCopy } from '../services/privateChat.js'
import { saveDraft as saveTopicDraft } from '../services/prompthistory.js'
/**
 * chat.js — Estado global del chat con historial persistente.
 *
 * Novedad: historial de conversaciones en localStorage.
 * Cada conversación tiene un ID, nombre auto-generado, y lista de mensajes.
 * El usuario puede cambiar entre conversaciones desde el SidePanel.
 */

import { createSignal } from 'solid-js'
import { createStore, produce } from 'solid-js/store'
import { t } from './i18n.js'
import { pushStep, closeSteps } from '../services/chatSteps.js'   // UI7-STEPS
import { nextTitle, healTitle } from '../services/convTitle.js'
import { playSound } from '../services/sound.js'
import { shouldSoundDone } from '../services/soundmap.js'
import { clientLog } from '../services/clientlog.js'
import { makeCoalescer } from '../services/coalesce.js'
import { createChatSyncer, mergeConversations, cacheSlice, isStub, toStub } from '../services/chatsync.js'
let _tSend = 0, _tFirst = 0
import { startBranch, switchBranch, branchArtifactsRequest, remapArtifacts } from '../services/branches.js'
import { truncateAt, anchorOf, canRedo, persistible, summaryRequestBody, applyPartialSummary, summaryMarkerInfo } from '../services/rewind.js'
import { forcedModel } from './activeModel.js'
import { kindOf, applyConvert, normalizeCode } from '../services/convKind.js'
import { setProjectLink } from '../services/projectsSync.js'
import { buildFork, archive, unarchive, expired, normalizeView, normalizeStyle } from '../services/sessionmenu.js'

// ── Historial de conversaciones ───────────────────────────────────────────────
const STORAGE_KEY = 'andromeda_conversations'
// Antes 20 y luego 100 con recorte destructivo. Ahora el backend (SQLite, /api/chats) guarda TODO sin tope y se escribe por conversación
// (services/chatsync.js). Estos límites solo dimensionan la CACHÉ de localStorage (arranque rápido); nunca se borra nada por ellos.
const MAX_CONVERSATIONS = 100
const CACHE_MAX_BYTES = 1.5 * 1024 * 1024
const _syncer = createChatSyncer()

function loadConversations() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    return raw ? JSON.parse(raw).map(healTitle) : []
  } catch { return [] }
}

// PERF-ARCH 2: los guardados en ráfaga (usuario → hueco de respuesta → respuesta final) se agrupan en uno (250 ms); al ocultar o
// cerrar la ventana se fuerza el pendiente. Antes cada uno serializaba y enviaba TODAS las conversaciones (hasta 12 MB).
const _saveCoalescer = makeCoalescer((convs) => persistConversations(convs), 250)
function saveConversations(convs) { _saveCoalescer.push(convs) }
export function flushConversationsNow() { _saveCoalescer.flush() }
if (typeof window !== 'undefined') {
  window.addEventListener('pagehide', flushConversationsNow)
  window.addEventListener('beforeunload', flushConversationsNow)
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') flushConversationsNow() })
}

function persistConversations(all) {
  const convs = savedOnly(all)
  // Caché pequeña (lo reciente, ≤1,5 MB) para arrancar al instante; la fuente de verdad es el backend.
  try { localStorage.setItem(STORAGE_KEY, cacheSlice(convs, CACHE_MAX_BYTES, MAX_CONVERSATIONS)) } catch {}
  // Solo viajan las conversaciones cambiadas (PUT /api/chats/{id}) y las quitadas por el usuario (DELETE).
  _syncer.push(convs).catch(() => {})
}

// Mientras no se ha leído el backend NO se sincroniza nada (una lista aún incompleta no debe borrar ni pisar): `hold` hasta hidratar.
if (typeof window !== 'undefined') _syncer.hold()
const HYDRATE_RETRY_MS = [2000, 6000, 20000, 60000]

/** Vuelca lo pendiente y espera a que el guardado termine (p. ej. antes de importar o de releer del backend). */
export async function settleConversationsSync() { flushConversationsNow(); await _syncer.idle() }

/** Rehidrata las conversaciones desde el backend al arrancar. Mezcla por id (no reemplaza): lo creado o editado antes de que respondiera
 * el backend se conserva. Si falla, reintenta con backoff y solo tras agotarlo suelta el guardado (lo local no se pierde: sube entero). */
export async function hydrateConversationsFromBackend(attempt = 0) {
  await settleConversationsSync()
  let ok = false
  try {
    // Arranque perezoso: solo RESÚMENES (sin mensajes); la conversación completa se pide al abrirla (ensureFull). Un backend antiguo ignora
    // `summary=1` y devuelve las completas: mergeConversations las trata igual que antes.
    const r = await fetch(`/api/uistate/${STORAGE_KEY}?summary=1`)
    if (r.ok) {
      const { value } = await r.json()
      ok = true
      if (Array.isArray(value) && value.length) {
        const { merged, fromRemote } = mergeConversations(conversations(), value.filter(c => !(c && _syncer.isForgotten(c.id))).map(toStub))   // lo que el usuario borró antes de hidratar no vuelve
        try { localStorage.setItem(STORAGE_KEY, cacheSlice(savedOnly(merged), CACHE_MAX_BYTES, MAX_CONVERSATIONS)) } catch {}
        _syncer.markSynced(fromRemote)
        setConversations(merged)
        purgeExpiredArchived()
      }
    }
  } catch {}
  if (ok || attempt >= HYDRATE_RETRY_MS.length) { _syncer.release(); if (!ok) console.warn('hidratación de chats desde el backend no disponible') }
  else setTimeout(() => hydrateConversationsFromBackend(attempt + 1), HYDRATE_RETRY_MS[attempt])
}

// ── Carga perezosa de la conversación completa (los resúmenes `_stub` no llevan mensajes y NUNCA se envían al backend) ──
const _loading = new Map()
/** Trae GET /api/chats/{id} y sustituye el resumen por la conversación completa. Devuelve la conversación (o null si no hay backend/404). */
export function ensureFull(id) {
  const cur = conversations().find(c => c.id === id)
  if (!cur) return Promise.resolve(null)
  if (!isStub(cur)) return Promise.resolve(cur)
  if (_loading.has(id)) return _loading.get(id)
  const pr = (async () => {
    try {
      const r = await fetch(`/api/chats/${encodeURIComponent(id)}`)
      if (!r.ok) return null
      const full = await r.json()
      if (!full || typeof full !== 'object') return null
      full.id = id
      Object.assign(full, healTitle(full))
      const now = conversations().find(c => c.id === id)
      if (!now) return null                                   // borrada mientras tanto
      if (!isStub(now)) return now                            // otra vía ya la completó
      _syncer.markSynced([full])
      setConversations(conversations().map(c => c.id === id ? full : c))
      return full
    } catch { return null } finally { _loading.delete(id) }
  })()
  _loading.set(id, pr)
  return pr
}
/** Ejecuta `fn` cuando la conversación esté completa (un cambio sobre un resumen se perdería o vaciaría el chat). Si no se puede cargar, no hace nada. */
function whenFull(id, fn) {
  const cur = conversations().find(c => c.id === id)
  if (!cur || !isStub(cur)) return fn()
  ensureFull(id).then((full) => { if (full) fn() })
}
/** Completa todas las conversaciones que sigan como resumen (respaldo/exportación). */
export async function ensureAllFull() {
  for (const c of conversations().filter(isStub)) await ensureFull(c.id)
}

// ── Estado principal ──────────────────────────────────────────────────────────
const [chatState, setChatState] = createStore({
  messages:       [],
  isStreaming:    false,
  error:          null,
  conversationId: null,
})

// Signal para el stream activo (token a token)
const [streamContent, setStreamContent]     = createSignal('')
const [streamRaw, setStreamRaw]             = createSignal('')   // respuestas individuales (antes de IA de salida)
const [outputStarted, setOutputStarted]     = createSignal(false)
const [streamProgress, setStreamProgress]   = createSignal(null) // {working:[ids], done, total} en multi-IA
const [streamPlaceholder, setStreamPlaceholder] = createSignal(null) // frase de espera mientras carga
export const [streamThinking, setStreamThinking] = createSignal('')
const [streamSteps, setStreamSteps] = createSignal([])               // UI7-STEPS: pasos visibles de la respuesta en curso
const [streamSpecialist, setStreamSpecialist] = createSignal(null)
const [streamSpecialists, setStreamSpecialists] = createSignal([])

// Historial de conversaciones
const [conversations, setConversations] = createSignal(loadConversations())
// 16-dic: el id activo vive en stores/activeConv.js (lo lee también agent.js) y cada respuesta en curso es de SU conversación.
import { activeConvId, setActiveConvId } from './activeConv.js'
// Tipo de las conversaciones nuevas: lo fija la pestaña (Code → 'code'). Los chats de Code tienen su propio historial.
const [defaultKind, setDefaultKindSignal] = createSignal('chat')
let _defaultCode = null
export function setDefaultKind(kind, code = null) { setDefaultKindSignal(kind === 'code' ? 'code' : 'chat'); _defaultCode = code }
export { defaultKind }

// Modo incógnito (services/privateChat.js): lo fija App; al salir, lo privado desaparece.
let _private = false
export function setPrivateMode(on) {
  if (!!on === _private) return
  _private = !!on
  if (_private) return
  const activa = conversations().find(c => c.id === activeConvId())
  setConversations(savedOnly(conversations()))
  if (isPrivate(activa)) newConversation(activa.projectId || null, kindOf(activa), activa.code?.folderId ?? null)
}
function _ensurePrivate() {
  const conv = conversations().find(c => c.id === activeConvId())
  if (!_private || isPrivate(conv)) return
  const id = crypto.randomUUID()
  setConversations([privateCopy(conv, { id, messages: persistible(chatState.messages), title: t('chat.new_conversation'), now: new Date().toISOString() }), ...conversations()])
  setActiveConvId(id)
  setChatState('conversationId', id)
}

// ── Acciones ──────────────────────────────────────────────────────────────────

export function addUserMessage(content, attachments = null) {
  playSound('send')
  _tSend = performance.now(); _tFirst = 0
  clientLog('chat · mensaje del usuario', '', { longitud: String(content || '').length, imagenes: attachments?.images?.length || 0, archivos: attachments?.files?.length || 0 })
  // attachments: { images: [dataURL], files: [{name, size}] }: van en el mensaje para verlos en la burbuja.
  if (!activeConvId()) {
    newConversation()
  }
  _ensurePrivate()
  const branches = _pendingBranches; _pendingBranches = null
  setChatState('messages', msgs => [
    ...msgs,
    { id: crypto.randomUUID(), role: 'user', attachments: attachments || undefined, content, timestamp: new Date().toISOString(), metadata: null,
      ...(branches ? { branches } : {}) }
  ])
  _persistCurrentConversation()     // 16-dic: el mensaje se guarda YA: la conversación deja de estar «vacía» y «Nueva» no la reutiliza
}

// ── Ramas: editar un mensaje conserva lo que venía después como otra versión (services/branches.js) ──
let _pendingBranches = null

/** Prepara editar el mensaje `index`: deja la conversación hasta ahí y recuerda las ramas para el mensaje nuevo. */
export function beginEdit(index) {
  if (chatState.isStreaming) return false
  const r = startBranch(chatState.messages, index)
  if (!r) return false
  _pendingBranches = r.branches
  const _old = chatState.messages.slice(index)
  setChatState('messages', r.prefix)
  _forkBranchArtifacts(index, _old)
  return true
}

/** ART2-030: la rama que se deja atrás conserva COPIAS de los artefactos que tocó (la rama viva sigue con los originales). Sin red o sin artefactos: no pasa nada. */
async function _forkBranchArtifacts(index, tail) {
  const body = branchArtifactsRequest(activeConvId(), tail[0]?.id, index, tail)
  if (!body) return
  try {
    const r = await fetch('/api/art2/branch', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    if (!r.ok) return
    const mapping = (await r.json()).mapping || {}
    if (!Object.keys(mapping).length) return
    const remapB = (b) => (b ? { ...b, tails: b.tails.map((t) => (t ? remapArtifacts(t, mapping) : t)) } : b)
    if (_pendingBranches) _pendingBranches = remapB(_pendingBranches)
    else {
      setChatState('messages', (msgs) => msgs.map((m, i) => (i === index && m.branches ? { ...m, branches: remapB(m.branches) } : m)))
      _persistCurrentConversation()
    }
  } catch { /* la rama se crea igual; los artefactos quedan compartidos */ }
}

/** CC-04: «resumir hasta/desde aquí». El servidor resume el tramo, archiva el original y reinyecta las reglas; aquí solo se sustituye el tramo
 * por el marcador. Devuelve {from,to,freed,archiveId} o null (sin cambios) si no se pudo. */
export async function summarizeRange(index, mode) {
  if (chatState.isStreaming) return null
  const msgs = chatState.messages
  const clean = persistible(msgs)
  if (clean.length !== msgs.length) return null                       // hay mensajes vacíos o en curso: los índices no coincidirían
  try {
    const r = await fetch('/api/cc/context/summarize-range', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(summaryRequestBody({ messages: clean, mode, index, convId: activeConvId() || '', model: forcedModel() || '' })) })
    if (!r.ok) return null
    const resp = await r.json()
    const next = applyPartialSummary(msgs, resp)
    if (!next) return null
    setChatState('messages', next); _persistCurrentConversation()
    return summaryMarkerInfo(resp)
  } catch { return null }
}

/** Cambia a otra versión del mensaje `index`. */
export function goToBranch(index, k) {
  if (chatState.isStreaming) return
  const next = switchBranch(chatState.messages, index, k)
  if (next !== chatState.messages) { setChatState('messages', next); _persistCurrentConversation() }
}

// ── Respuestas en curso POR CONVERSACIÓN (16-dic) ─────────────────────────────────────────────────────────────
// Antes el texto en vivo, `isStreaming` y el mensaje en curso eran globales: al salir de un chat que generaba y abrir otro, la respuesta
// aparecía en el nuevo y un mensaje nuevo se cargaba en el anterior. Ahora cada respuesta se identifica por su `requestId` y pertenece a la
// conversación donde se pidió; si esa conversación no está abierta, el texto se acumula aparte y se guarda en ELLA al terminar.
const _inflight = new Map()          // convId → { reqId, msg, content, raw, specialists, outputStarted }
const _reqConv = new Map()           // reqId → convId
const [inflightIds, setInflightIds] = createSignal([])
const _syncInflight = () => setInflightIds([..._inflight.keys()])
/** Conversaciones con una respuesta en curso (para marcarlas en la lista y volver a ellas). */
export { inflightIds }
export function isConvStreaming(id) { return _inflight.has(id) }
const _isActive = (convId) => convId != null && convId === activeConvId()
const _entryFor = (requestId) => {
  const convId = requestId != null ? _reqConv.get(requestId) : activeConvId()
  const e = convId != null ? _inflight.get(convId) : null
  return e && (requestId == null || requestId === e.reqId) ? { convId, e } : null
}

export const isRequestLive = (id) => id != null && !!_entryFor(id)

// Las miniaturas pueden terminar cuando ya se está leyendo otra conversación.
export function attachThumbnails(requestId, thumbnails) {
  const hit = _entryFor(requestId)
  if (!hit || !thumbnails.length) return
  const { convId, e } = hit
  const update = m => m.id === e.userId ? { ...m, attachments: { ...m.attachments, images: thumbnails } } : m
  if (_isActive(convId)) {
    setChatState('messages', msgs => msgs.map(update))
    _persistCurrentConversation()
  } else {
    const next = conversations().map(c => c.id === convId ? { ...c, messages: c.messages.map(update) } : c)
    setConversations(next)
    saveConversations(next)
  }
}

// Resumen efímero para la barra global. No incluye texto de mensajes ni trazas.
const [turns, setTurns] = createSignal([])
export { turns }
function updateTurn(reqId, state) {
  setTurns(rows => rows.map(row => row.reqId === reqId ? { ...row, state } : row))
}
function finishTurn(reqId, state) {
  updateTurn(reqId, state)
  const timer = setTimeout(() => setTurns(rows => rows.filter(row => row.reqId !== reqId)), 8000)
  timer.unref?.()
}

export function startAssistantMessage(requestId, privateChat = false) {
  clientLog('chat · respuesta iniciada', '', { id: requestId, espera_ms: _tSend ? Math.round(performance.now() - _tSend) : null })
  const convId = activeConvId()
  const msg = { id: requestId, role: 'assistant', content: '', streaming: true, timestamp: new Date().toISOString(), metadata: null }
  if (convId) {
    _inflight.set(convId, { userId: chatState.messages.at(-1)?.id, reqId: requestId, msg, content: '', raw: '', specialists: [], outputStarted: false })
    _reqConv.set(requestId, convId)
    setTurns(rows => [...rows.filter(row => row.id !== convId),
      { id: convId, reqId: requestId, privateChat, state: 'thinking' }])
    _syncInflight()
  }
  setStreamThinking('')
  setChatState('isStreaming', true)
  setChatState('messages', msgs => [...msgs, msg])
  setStreamContent('')
  setStreamPlaceholder(null)
  setStreamSteps([])
  setStreamSpecialist(null)
}

/** `requestId` (opcional) ata el fragmento a su conversación; sin él, va a la respuesta en curso de la conversación abierta. */
export function appendToken(token, specialistId, stage, requestId = null, info = null) {
  const hit = _entryFor(requestId)
  if (requestId != null && !hit) return
  if (hit && token && stage !== 'working' && stage !== 'progress') {
    hit.e.placeholder = null
    if (!hit.e.writing) {
      hit.e.writing = true
      updateTurn(hit.e.reqId, 'writing')
    }
  }
  if (hit && !_isActive(hit.convId)) {                   // la conversación no está abierta: se acumula aparte, sin tocar la pantalla
    const e = hit.e
    if (stage === 'working' || stage === 'progress') { if (specialistId && !e.specialists.includes(specialistId)) e.specialists.push(specialistId); return }
    if ((stage === 'output_ai' || stage === 'fusion') && !e.outputStarted) { e.outputStarted = true; e.content = '' }
    e.content += token || ''
    if (specialistId && !e.specialists.includes(specialistId)) e.specialists.push(specialistId)
    return
  }
  if (!_tFirst && stage !== 'working' && token) { _tFirst = performance.now(); clientLog('chat · primer token', '', { desde_envio_ms: _tSend ? Math.round(_tFirst - _tSend) : null, especialista: specialistId || null }) }
  // Multi-IA: mientras las IAs trabajan, mostramos progreso (no tokens crudos).
  if (stage === 'working') {
    setStreamProgress(prev => {
      const working = prev?.working || []
      const total = prev?.total || 0
      return { working: working.includes(specialistId) ? working : [...working, specialistId],
               done: prev?.done || 0, total }
    })
    if (specialistId) setStreamSpecialists(prev => prev.includes(specialistId) ? prev : [...prev, specialistId])
    if (hit && specialistId && !hit.e.specialists.includes(specialistId)) hit.e.specialists.push(specialistId)
    return
  }
  if (stage === 'progress') {
    if (Number.isFinite(info?.done) && Number.isFinite(info?.total) && info.total > 0) {
      setStreamProgress(prev => ({ working: prev?.working || [], done: info.done, total: info.total }))
    }
    return
  }

  // La respuesta final limpia (IA de salida o fusión) reemplaza el indicador.
  if (stage === 'output_ai' || stage === 'fusion') {
    if (!outputStarted()) {
      setOutputStarted(true)
      setStreamProgress(null)     // quitar el indicador de "trabajando"
      setStreamContent('')        // empezar limpio
      if (hit) { hit.e.outputStarted = true; hit.e.content = '' }
    }
    setStreamContent(prev => prev + token)
    if (hit) hit.e.content += token || ''
    return
  }

  // 1 IA: streaming normal token a token.
  if (streamPlaceholder()) setStreamPlaceholder(null)  // primer token: quitar la frase de espera
  if (((hit ? hit.e.steps : streamSteps()) || []).at(-1)?.phase !== 'writing') _stepFor(hit, { phase: 'writing', label: t('phase.writing') })
  setStreamContent(prev => prev + token)
  if (hit) hit.e.content += token || ''
  if (specialistId) {
    setStreamSpecialist(specialistId)
    setStreamSpecialists(prev => prev.includes(specialistId) ? prev : [...prev, specialistId])
    if (hit && !hit.e.specialists.includes(specialistId)) hit.e.specialists.push(specialistId)
  }
}

/** Cierra la respuesta en SU conversación. Si no es la abierta, se escribe directamente en el historial de esa conversación. */
function _closeElsewhere(convId, requestId, patch) {
  const apply = () => {
    const conv = conversations().find(c => c.id === convId)
    if (!conv) return
    const msgs = (conv.messages || []).filter(m => m.id !== requestId)
    const updated = conversations().map(c => c.id === convId ? { ...c, messages: [...msgs, patch], updatedAt: new Date().toISOString() } : c)
    setConversations(updated)
    saveConversations(updated)
  }
  whenFull(convId, apply)
}
function _forget(convId, requestId) {
  _inflight.delete(convId)
  _reqConv.delete(requestId)
  _syncInflight()
}

export function finalizeMessage(requestId, metadata) {
  if (!isRequestLive(requestId)) return
  const hit = _entryFor(requestId)
  finishTurn(requestId, metadata?.cancelled ? 'cancelled' : 'done')
  // SND-04: «terminado» solo si tardó más de 8 s o la ventana no tenía el foco (una vez por respuesta)
  if (shouldSoundDone('chat', _tSend ? performance.now() - _tSend : 0, typeof document === 'undefined' || document.hasFocus())) playSound('task_done', { op: 'chat:' + requestId })
  if (hit && !_isActive(hit.convId)) {
    const e = hit.e
    const finalMeta = { ...metadata }
    if (e.steps?.length && !finalMeta.agent_steps) finalMeta.chat_steps = closeSteps(e.steps)
    if (!finalMeta.specialists_used?.length && e.specialists.length) finalMeta.specialists_used = [...e.specialists]
    clientLog('chat · respuesta completa (en otra conversación)', '', { id: requestId, chars: e.content.length })
    _forget(hit.convId, requestId)
    if (e.content) _closeElsewhere(hit.convId, requestId, { ...e.msg, content: e.content, streaming: false, metadata: finalMeta, ...(e.raw?.trim() ? { rawResponses: e.raw } : {}) })
    return
  }
  clientLog('chat · respuesta completa', '', { id: requestId, total_ms: _tSend ? Math.round(performance.now() - _tSend) : null, chars: streamContent().length, metadata: metadata ? JSON.parse(JSON.stringify(metadata, (k, v) => (typeof v === 'string' && v.length > 300 ? v.slice(0, 300) + '…' : v))) : null })
  const content = streamContent()
  // Garantizar que las medallas de especialistas no desaparezcan:
  // si el backend no mandó specialists_used, usar los acumulados durante el stream
  const seen = streamSpecialists()
  const finalMeta = { ...metadata }
  const pasos = closeSteps(hit?.e.steps || streamSteps())                    // UI7-STEPS: el resumen queda en el mensaje
  if (pasos.length && !finalMeta.agent_steps) finalMeta.chat_steps = pasos
  if (!finalMeta.specialists_used || finalMeta.specialists_used.length === 0) {
    if (seen.length > 0) finalMeta.specialists_used = seen
  }
  setChatState(produce(state => {
    const msg = state.messages.find(m => m.id === requestId)
    if (msg) {
      msg.content = content; msg.streaming = false; msg.metadata = finalMeta
      const raw = streamRaw()
      if (raw && raw.trim()) msg.rawResponses = raw   // respuestas individuales (desplegable)
    }
  }))
  if (hit) _forget(hit.convId, requestId)
  setChatState('isStreaming', !!(activeConvId() && _inflight.has(activeConvId())))   // otra respuesta de ESTE chat podría seguir
  setStreamContent('')
  setStreamSpecialist(null)
  setStreamSpecialists([])
  // Persistir conversación actualizada
  _persistCurrentConversation()
}

/** CODE-04: añade datos al metadata de un mensaje ya cerrado (p. ej. la decisión sobre el plan) y lo persiste. */
export function patchMessageMeta(id, patch) {
  setChatState(produce(state => {
    const msg = state.messages.find(m => m.id === id)
    if (msg) msg.metadata = { ...(msg.metadata || {}), ...patch }
  }))
  _persistCurrentConversation()
}

/** CODE-04: plan aprobado que hay que ejecutar ({plan, fp}); lo recoge el chat y lanza el turno de ejecución. */
export const [planRun, setPlanRun] = createSignal(null)

// ── CODE-07: volver a un punto también en la conversación (la cola retirada se puede rehacer mientras no se escriba otra cosa) ──
// La cola vive aquí mientras la ventana está abierta; CodePanel además la guarda en el servidor (disco, o solo memoria en incógnito)
// para poder rehacer tras recargar o reiniciar. El ancla (cuántos mensajes quedan y cuál es el último) evita pegar la cola si la conversación siguió.
let _rewindTail = null
let _rewindAnchor = null
export function rewindConversation(cp) {
  if (chatState.isStreaming) return false
  const r = truncateAt(chatState.messages, cp)
  if (!r) return false
  _rewindTail = r.tail
  _rewindAnchor = anchorOf(r.prefix)
  setChatState('messages', r.prefix)
  _persistCurrentConversation()
  return true
}
/** Lo que hay que guardar en el servidor tras `rewindConversation` ({tail, anchor}) o null. */
export function rewindSnapshot() { return _rewindTail ? { tail: _rewindTail, anchor: _rewindAnchor } : null }
export function clearRewindTail() { _rewindTail = null; _rewindAnchor = null }
/** `saved` = cola leída del servidor ({messages, anchor}) cuando se recargó la ventana. Devuelve false si no hay cola o la conversación siguió. */
export function redoConversation(saved = null) {
  const tail = saved?.messages ?? _rewindTail
  const anchor = saved?.anchor ?? _rewindAnchor
  if (!tail?.length || chatState.isStreaming) return false
  if (!canRedo(chatState.messages, anchor)) return false
  setChatState('messages', [...chatState.messages, ...tail])
  clearRewindTail()
  _persistCurrentConversation()
  return true
}

/** `meta`: lo que sí quedó hecho antes del fallo (p. ej. los archivos creados), para que siga a la vista. */
export function failMessage(requestId, errorMsg, meta = null) {
  if (!isRequestLive(requestId)) return
  finishTurn(requestId, 'failed')
  playSound('error', { op: 'chat-err:' + requestId })
  clientLog('chat · respuesta FALLÓ', String(errorMsg || ''), { id: requestId, total_ms: _tSend ? Math.round(performance.now() - _tSend) : null }, 'error')
  const hit = _entryFor(requestId)
  if (typeof window !== 'undefined' && errorMsg !== t('img.cancelled')) window.dispatchEvent(new CustomEvent('andromeda:chat-failed', { detail: { active: !hit || _isActive(hit.convId) } }))   // alertWatch.js
  if (hit && !_isActive(hit.convId)) {                     // falló en otra conversación: el error queda en ELLA
    _forget(hit.convId, requestId)
    _closeElsewhere(hit.convId, requestId, { ...hit.e.msg, content: errorMsg, streaming: false, error: true, ...(meta ? { metadata: { ...hit.e.msg.metadata, ...meta } } : {}) })
    return
  }
  setChatState(produce(state => {
    const msg = state.messages.find(m => m.id === requestId)
    if (msg) { msg.content = errorMsg; msg.streaming = false; msg.error = true; if (meta) msg.metadata = { ...msg.metadata, ...meta } }
  }))
  if (hit) _forget(hit.convId, requestId)
  setChatState('isStreaming', !!(activeConvId() && _inflight.has(activeConvId())))
  setStreamContent('')
  setStreamSpecialist(null)
}

/** ¿Se puede repetir o editar el último intercambio? No si responde aún, ni si el mensaje llevaba adjuntos (se perderían). */
export function canRedoLast() {
  const m = chatState.messages
  if (chatState.isStreaming || m.length < 2) return false
  const a = m[m.length - 1], u = m[m.length - 2]
  return a.role === 'assistant' && !a.streaming && u.role === 'user' && !u.attachments
}

/** Quita el último intercambio (usuario + respuesta) y devuelve lo que escribió el usuario; null si no se puede. */
export function popLastTurn() {
  if (!canRedoLast()) return null
  const m = chatState.messages
  const text = m[m.length - 2].content
  setChatState('messages', m.slice(0, -2))
  _persistCurrentConversation()
  return text
}

// Al cambiar de modo solo se sustituye la vista. Los turnos en segundo plano
// siguen recibiendo datos por reqId aunque la otra lista esté vacía.
export function activateKind(want) {
  const list = conversations()
  const current = list.find(c => c.id === activeConvId())
  if (current && kindOf(current) === want) return
  const candidates = list.filter(c => !c.archived && kindOf(c) === want)
  const target = candidates.find(c => _inflight.has(c.id)) || (want === 'code' && candidates[0])
  if (target) loadConversation(target.id)
  else if (current || activeConvId()) clearMessages()
}

export function clearMessages() {
  clientLog('chat · mensajes vaciados')
  setChatState('messages', [])
  _showLive(null)
  setActiveConvId(null)
  setChatState('conversationId', null)
}

// ── Gestión de conversaciones ─────────────────────────────────────────────────

/** Pone en pantalla el estado en vivo de la conversación que se abre (o lo limpia si no genera nada). */
function _showLive(live) {
  setChatState('isStreaming', !!live)
  setStreamContent(live ? live.content : '')
  setStreamRaw(live ? (live.raw || '') : '')
  setStreamThinking(live?.thinking || '')
  setOutputStarted(!!live?.outputStarted)
  setStreamProgress(null)
  setStreamPlaceholder(live?.placeholder || null)
  setStreamSteps(live?.steps || [])
  setStreamSpecialist(null)
  setStreamSpecialists(live ? [...live.specialists] : [])
}

export function projectTopic(pid,topic,key) {
  const existing=conversations().find(c=>c.projectId===pid && c.topicKey===key)
  if(existing) return existing.id
  const id=crypto.randomUUID()
  if(!saveTopicDraft(id,topic)) throw new Error(t('err.retry'))
  const entry={id,projectId:pid,topicKey:key,title:topic.slice(0,84),messages:[],createdAt:new Date().toISOString()}
  const next=[entry,...conversations()]
  setConversations(next)
  saveConversations(next)
  linkConversationToProject(pid,id)
  return id
}

export function newConversation(projectId = null, kind = defaultKind(), folderId = null) {
  playSound('new_item')
  clientLog('chat · conversación nueva', '', { proyecto: projectId, tipo: kind })
  if (kind === 'code') projectId = null            // un chat de Code no cuelga de un proyecto
  // Se reutiliza la conversación vacía, si es del MISMO proyecto (o las dos sin él).
  const codeDefaults = kind === 'code' ? (typeof _defaultCode === 'function' ? _defaultCode() : _defaultCode) : null
  const emptyConv = conversations().find(c => !isStub(c) && !c.topicKey && c.messages.length === 0 && kindOf(c) === kind && isPrivate(c) === _private && !_inflight.has(c.id)
                                           && (kind !== 'code' || (c.code?.folderId || '') === (folderId ?? codeDefaults?.folderId ?? ''))
                                           && (c.projectId || null) === (projectId || null))
  if (emptyConv) {
    setActiveConvId(emptyConv.id)
    setChatState('conversationId', emptyConv.id)
    setChatState('messages', [])
    _showLive(null)
    return emptyConv.id
  }

  const id = crypto.randomUUID()
  setActiveConvId(id)
  setChatState('conversationId', id)
  setChatState('messages', [])
  _showLive(null)
  const conv = { id, title: t('chat.new_conversation'), createdAt: new Date().toISOString(),
                 messages: [], ...(projectId ? { projectId } : {}), ...(_private ? { private: true } : {}),
                 ...(kind === 'code' ? { kind: 'code', code: normalizeCode(folderId == null ? codeDefaults || {} : { folderId }) } : {}) }
  const updated = [conv, ...conversations()]
  setConversations(updated)
  saveConversations(updated)
  if (projectId && !_private) linkConversationToProject(projectId, id)
  return id
}

/** Proyecto de la conversación activa (o null). */
export function activeProject() {
  const conv = conversations().find(c => c.id === activeConvId())
  if (!conv?.projectId) return null
  try {
    const lista = JSON.parse(localStorage.getItem('andromeda_projects') || '[]')
    return lista.find(p => p.id === conv.projectId) || null
  } catch { return null }
}

/** Convierte una conversación de chat a Code o al revés (ver services/convKind.js). Devuelve la conversación nueva o lanza si falta carpeta. */
export function convertConversation(id, to, code = null) {
  const conv = conversations().find(c => c.id === id)
  if (!conv) return null
  if (isStub(conv)) { whenFull(id, () => convertConversation(id, to, code)); return null }
  const next = applyConvert(conv, to, code)
  if (conv.projectId && !next.projectId) unlinkConversationFromProject(conv.projectId, id)
  const updated = conversations().map(c => c.id === id ? next : c)
  setConversations(updated)
  saveConversations(updated)
  return next
}

/** Guarda la configuración de Code (carpeta, perfil, permisos) en la conversación de Code. */
export function setConvCode(id, code) {
  if (isStub(conversations().find(c => c.id === id))) return whenFull(id, () => setConvCode(id, code))
  const conv = conversations().find(c => c.id === id)
  if (!conv || kindOf(conv) !== 'code') return
  const cfg = normalizeCode(code)
  if (JSON.stringify(cfg) === JSON.stringify(conv.code)) return
  const updated = conversations().map(c => c.id === id ? { ...c, code: cfg } : c)
  setConversations(updated)
  saveConversations(updated)
}

function unlinkConversationFromProject(projectId, convId) { setProjectLink(projectId, convId, false) }

function linkConversationToProject(projectId, convId) { setProjectLink(projectId, convId, true) }

export function loadConversation(id) {
  clientLog('chat · abrir conversación', '', { id })
  const conv = conversations().find(c => c.id === id)
  if (!conv) return
  setActiveConvId(id)
  setChatState('conversationId', id)
  const live = _inflight.get(id)                               // 16-dic: volver a una conversación que sigue generando la muestra en curso
  const base = (conv.messages || []).filter(m => !live || m.id !== live.reqId)
  setChatState('messages', live ? [...base, live.msg] : base)
  _showLive(live)
  if (isStub(conv)) {                                         // resumen: se muestra vacío y se completa en cuanto llega del backend
    ensureFull(id).then((full) => {
      if (!full || activeConvId() !== id) return
      const nuevos = chatState.messages.filter(m => !(full.messages || []).some(x => x.id && x.id === m.id))   // lo escrito mientras cargaba (y la respuesta en curso)
      setChatState('messages', [...(full.messages || []), ...nuevos])
      if (nuevos.length) _persistCurrentConversation()
    })
  }
}

export function deleteConversation(id) {
  playSound('delete')
  clientLog('chat · conversación borrada', '', { id })
  const updated = conversations().filter(c => c.id !== id)
  setConversations(updated)
  _syncer.forget(id)                                // DELETE explícito aunque aún no constara como sincronizada
  saveConversations(updated)
  if (activeConvId() === id) clearMessages()
}

export function renameConversation(id, title) {
  if (isStub(conversations().find(c => c.id === id))) return whenFull(id, () => renameConversation(id, title))
  setConversations(prev => prev.map(c => c.id === id ? { ...c, title, titled: true } : c))
  saveConversations(conversations())
}

// ── Menú de sesión (CODE-09) ──────────────────────────────────────────────────
const patchConv = (id, fn) => { if (isStub(conversations().find(c => c.id === id))) return whenFull(id, () => patchConv(id, fn)); const updated = conversations().map(c => c.id === id ? fn(c) : c); setConversations(updated); saveConversations(updated) }

/** Archiva (se conserva `RETENTION_DAYS` días; no toca la carpeta ni el worktree). El aviso de cambios sin guardar lo hace la interfaz antes de llamar. */
export function archiveConversation(id) {
  patchConv(id, c => archive(c, Date.now()))
  if (activeConvId() === id) clearMessages()
}
export function unarchiveConversation(id) { patchConv(id, unarchive) }

/** Quita solo el REGISTRO de sesiones archivadas con el plazo vencido; carpetas, worktrees y puntos de control no se tocan. */
export function purgeExpiredArchived(now = Date.now()) {
  const gone = new Set(expired(conversations(), now).map(c => c.id))
  if (!gone.size) return 0
  const updated = conversations().filter(c => !gone.has(c.id))
  setConversations(updated); saveConversations(updated)
  return gone.size
}

export function setSection(id, name) {
  patchConv(id, c => ({ ...c, section: String(name || '').trim().slice(0, 60) }))
}
export function setConversationView(id, view) { patchConv(id, c => ({ ...c, view: normalizeView(view) })) }
export function setConversationStyle(id, style) { patchConv(id, c => ({ ...c, outputStyle: normalizeStyle(style) })) }
/** Quita el estilo propio de la conversación: vuelve a valer el de Ajustes. */
export function clearConversationStyle(id) { patchConv(id, c => { const { outputStyle: _o, ...rest } = c; return rest }) }

/** Bifurca la sesión `id` hasta el mensaje `index`. Los secretos se enmascaran en el servidor ANTES de copiar. `folderId` lo elige el usuario. */
export async function forkConversation(id, index, { folderId } = {}) {
  await ensureFull(id)
  const conv = conversations().find(c => c.id === id)
  if (!conv || isStub(conv)) return null
  const { default: axios } = await import('axios')
  const slice = (conv.messages || []).slice(0, index + 1)
  const r = await axios.post('/api/code/session/redact', { messages: slice })
  const fork = buildFork(conv, index, r.data.messages, { folderId, id: crypto.randomUUID(), now: Date.now() })
  const updated = [fork, ...conversations()]
  setConversations(updated); saveConversations(updated)
  loadConversation(fork.id)
  return fork
}

/** Transcripción en Markdown (sin secretos) según la vista pedida. Devuelve { markdown, filename, redacted }. */
export async function sessionTranscript(id, view) {
  await ensureFull(id)
  const conv = conversations().find(c => c.id === id)
  if (!conv || isStub(conv)) return null
  const { default: axios } = await import('axios')
  return (await axios.post('/api/code/session/transcript', { title: conv.title || '', messages: conv.messages || [], view: normalizeView(view || conv.view) })).data
}

export function toggleFavorite(id) {
  if (isStub(conversations().find(c => c.id === id))) return whenFull(id, () => toggleFavorite(id))
  const updated = conversations().map(c => c.id === id ? { ...c, favorite: !c.favorite } : c)
  setConversations(updated)
  saveConversations(updated)
}

/** Respaldo: descarga todas las conversaciones como archivo JSON. */
export async function exportConversations() {
  await ensureAllFull()                                       // el respaldo no puede llevar resúmenes vacíos
  const { default: axios } = await import('axios')
  // Intentar primero el backend (funciona en el binario de escritorio, donde la
  // descarga de Blobs del navegador no está disponible). Si falla, caer al Blob.
  try {
    const r = await axios.post('/api/backup/export', { conversations: savedOnly(conversations()) })
    if (r.data?.success) {
      return { method: 'file', path: r.data.path, conversations: r.data.conversations, memories: r.data.memories }
    }
  } catch {}
  // Fallback web: descarga por Blob
  let memories = []
  try {
    const r = await axios.get('/api/memory/list')
    memories = r.data.memories || []
  } catch {}
  downloadBackup(savedOnly(conversations()), memories)
  return { method: 'download' }
}

/** Restaura conversaciones desde un archivo de respaldo. Fusiona sin duplicar
 *  por id; las importadas que ya existen se omiten. Devuelve cuántas añadió. */
export async function importConversations(jsonText) {
  let parsed
  try { parsed = JSON.parse(jsonText) } catch { throw new Error(t('err.invalid_file')) }
  const incoming = Array.isArray(parsed) ? parsed : parsed.conversations
  if (!Array.isArray(incoming)) throw new Error(t('err.no_conversations'))
  const existingIds = new Set(conversations().map(c => c.id))
  const toAdd = incoming.filter(c => c && c.id && !existingIds.has(c.id))
  const merged = [...toAdd, ...conversations()]   // sin recorte: el backend guarda todo
  setConversations(merged)
  saveConversations(merged)
  // Restaurar memorias si el backup las incluye (formato v2+)
  const memAdded = await restoreMemories(parsed?.memories)
  return { conversations: toAdd.length, memories: memAdded }
}

function _persistCurrentConversation() {
  const id = activeConvId()
  if (!id) return
  if (isStub(conversations().find(c => c.id === id))) return   // aún sin cargar: guardar ahora sustituiría los mensajes reales por los nuevos (loadConversation lo reintenta)
  const msgs = chatState.messages.filter(m => !m.streaming && m.content)
  if (msgs.length === 0) return
  const title = nextTitle(conversations().find(c => c.id === id), msgs, t('chat.new_conversation'))
  const updated = conversations().map(c =>
    c.id === id ? { ...c, title, messages: msgs, updatedAt: new Date().toISOString() } : c
  )
  if (!updated.find(c => c.id === id)) {
    updated.unshift({ id, title, messages: msgs, ...(_private ? { private: true } : {}), createdAt: new Date().toISOString(), updatedAt: new Date().toISOString() })
  }
  setConversations(updated)
  saveConversations(updated)
}

export function appendThinking(piece, requestId) {
  const hit = _entryFor(requestId)
  if (!hit || !piece) return
  hit.e.thinking = ((hit.e.thinking || '') + piece).slice(0, 30000)
  if (_isActive(hit.convId)) setStreamThinking(hit.e.thinking)
}

export function showPlaceholder(phrase, powerLevel, requestId = null, phase = null) {
  const hit = _entryFor(requestId)
  if (requestId != null && !hit) return
  if (hit) {
    if (!hit.e.writing && ['queued', 'thinking', 'searching'].includes(phase)) updateTurn(hit.e.reqId, phase)
    hit.e.placeholder = phrase || null
    _stepFor(hit, { phase: phase || 'thinking', label: phrase || '' })
    if (!_isActive(hit.convId)) return
  } else _stepFor(null, { phase: phase || 'thinking', label: phrase || '' })
  setStreamPlaceholder(phrase || null)
  if (powerLevel) setStreamSpecialist(null)
}

// UI7-STEPS: un paso por fase real, en la entrada de la conversación (sobrevive a cambiar de chat) y en pantalla si es la abierta.
function _stepFor(hit, step) {
  if (hit) {
    hit.e.steps = pushStep(hit.e.steps || [], step)
    if (_isActive(hit.convId)) setStreamSteps(hit.e.steps)
  } else setStreamSteps(pushStep(streamSteps(), step))
}

export { chatState, streamContent, streamSpecialist, conversations, activeConvId, streamRaw, outputStarted, streamProgress, streamPlaceholder, streamSteps }


// Prompt elegido fuera del chat (p. ej. en Configuración → Biblioteca) que el
// chat debe escribir en su campo al abrirse.
export const [pendingPrompt, setPendingPrompt] = createSignal(null)

// Texto que el chat debe ENVIAR ya (p. ej. «Hacerlo ahora» del verificador dijo/hizo).
export const [sendRequest, setSendRequest] = createSignal(null)

/** Marca como ignoradas las afirmaciones sin verificar de un mensaje (se guarda con la conversación). */
export function dismissClaims(messageId) {
  setChatState(produce(state => {
    const msg = state.messages.find(m => m.id === messageId)
    if (msg?.metadata) msg.metadata = { ...msg.metadata, claims_dismissed: true }
  }))
  _persistCurrentConversation()
}


// Imagen original de cada miniatura enviada en esta sesión. El historial guarda
// miniaturas para no llenar el almacenamiento; al ampliar se usa el original si
// está disponible (ampliar una miniatura de 480 px se veía borroso).
export const imagenesCompletas = new Map()
