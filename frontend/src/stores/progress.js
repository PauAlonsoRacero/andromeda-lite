/**
 * progress.js — Estado del panel Progreso/Salidas/Usado DERIVADO del registro de eventos (Fase 4).
 * Nada se actualiza a mano: se sincronizan eventos (idempotente, por seq, con huecos pedidos de nuevo) y se vuelve a derivar.
 * Las actualizaciones de pantalla se agrupan en un fotograma (requestAnimationFrame).
 */
import { createSignal, createMemo, createEffect, onCleanup } from 'solid-js'
import { chatState, activeConvId } from './chat.js'
import { ProgressIndex, initialNav, navSelect, navBackToLive, navView, workSince, cutSeq, deriveOutputs, deriveUsed, mergeUsedFromMessages, announcement } from '../services/progress.js'

const indexes = new Map()                          // sessionId → ProgressIndex
const [tick, setTick] = createSignal(0)
const [nav, setNav] = createSignal(initialNav())
export const [liveMsg, setLiveMsg] = createSignal('')

let raf = 0
const frame = (fn) => (typeof requestAnimationFrame === 'function' ? requestAnimationFrame(fn) : setTimeout(fn, 16))
const bump = () => { if (raf) return; raf = frame(() => { raf = 0; setTick(t => t + 1) }) }

export const sessionId = () => activeConvId() || chatState.conversationId || 'agent'
const idx = (sid) => { let i = indexes.get(sid); if (!i) { i = new ProgressIndex({}); indexes.set(sid, i) } return i }

/** Pide al servidor lo que falta (después del último seq contiguo) hasta no quedar nada; fusiona de forma idempotente. */
export async function syncEvents(sid = sessionId()) {
  const ix = idx(sid)
  for (let guard = 0; guard < 20; guard++) {
    let r
    try { r = await fetch(`/api/session/${encodeURIComponent(sid)}/events?after=${ix.contiguousSeq}&limit=1000`) } catch { return }
    if (!r.ok) return
    const j = await r.json()
    ix.ingest(j.events || [])
    bump()
    if ((j.count || 0) < 1000) return
  }
}

const running = () => !!chatState.isStreaming
export const events = createMemo(() => { tick(); return idx(sessionId()).events.slice() })
// Latido (9.2.4): el reloj solo avanza mientras hay una ejecución viva; el reducer sigue siendo puro (recibe `now`).
const [clock, setClock] = createSignal(Date.now())
let clockTimer = 0
createEffect(() => {
  if (running() && !clockTimer) clockTimer = setInterval(() => setClock(Date.now()), 10000)
  else if (!running() && clockTimer) { clearInterval(clockTimer); clockTimer = 0 }
})
let labelsRef = {}   // declarada ANTES del memo que la lee (si no, TDZ al cargar el módulo de forma diferida)
export const progress = createMemo(() => { tick(); const ix = idx(sessionId()); ix.opts.runActive = running(); ix.opts.labels = labelsRef; ix.opts.now = running() ? clock() : 0; return ix.seek() })
export const setProgressLabels = (l) => { labelsRef = l || {}; bump() }

export const navState = nav
export const view = createMemo(() => { const p = progress(); return navView(nav(), p, workSince(events(), nav().baseSeq)) })
export const selectedStep = createMemo(() => progress().steps.find(s => s.id === view().selectedId) || null)
/** Estado «al terminar el paso seleccionado»; sin selección o en vivo = todo. */
export const cut = createMemo(() => { const v = view(); const s = selectedStep(); return v.readOnly && s ? cutSeq(s, progress()) : Infinity })
export const outputs = createMemo(() => deriveOutputs(events(), cut()))
export const usedRows = createMemo(() => mergeUsedFromMessages(deriveUsed(events(), cut()), chatState.messages))

export const selectStep = (id) => setNav(navSelect(nav(), id, progress()))
export const backToLive = () => setNav(navBackToLive(nav(), progress()))
export const resetNav = () => setNav(initialNav())

/** Restaurar es una acción aparte: añade `rewind` al registro (nunca borra). Los archivos se restauran con «Deshacer» en Salidas. */
export async function rewindTo(seq, sid = sessionId()) {
  const r = await fetch(`/api/session/${encodeURIComponent(sid)}/rewind`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ to_seq: seq }) })
  if (r.ok) { await syncEvents(sid); resetNav() }
  return r.ok
}

/** Montar en el panel: sincroniza al abrir, al empezar/terminar una respuesta y mientras se genera (cada 350 ms). */
export function useProgressSync(isOpen) {
  let timer = null, lastAt = -Infinity, prev = null
  createEffect(() => { isOpen(); chatState.isStreaming; sessionId(); syncEvents() })
  createEffect(() => {
    clearInterval(timer)
    if (chatState.isStreaming) {
      let pending = false
      timer = setInterval(async () => {
        if (pending) return
        pending = true
        try { await syncEvents() } finally { pending = false }
      }, 350)
    }
  })
  createEffect(() => {                                   // región aria-live: solo cambios de paso, con límite de frecuencia
    const p = progress()
    const a = announcement(prev, p, Date.now(), lastAt)
    if (a) { lastAt = Date.now(); setLiveMsg(a.kind === 'start' ? a.text : ''); }
    prev = p
  })
  onCleanup(() => clearInterval(timer))
}
