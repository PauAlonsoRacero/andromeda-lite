/**
 * artcollab.js — cliente de la colaboración persona↔agente (ART2-006/007/008/009/010). Sin DOM ni Solid: se prueba con `node --test`.
 * Llamadas a /api/art/{id}/… (routes/art_collab.py), vigilante de revisiones y resaltado temporal de lo que cambió el agente.
 */
import { api } from '../../services/artifactfw.js'

export const postBlocks = (id, base, ops, actor = 'user', coalesce = false) => api(`/${id}/blocks`, { body: { base_revision: base, ops, actor, ...(coalesce ? { coalesce: true } : {}) } })
export const ensureBlockIds = (id) => api(`/${id}/blocks/ensure-ids`, { body: {} })
export const getRevision = (id) => api(`/${id}/revision`)
export const getDiff = (id, rev) => api(`/${id}/revisions/${rev}/diff`)
export const undoRevision = (id, rev, partial = false) => api(`/${id}/revisions/${rev}/undo`, { body: { partial } })
export const listComments = (id, status) => api(`/${id}/comments${status ? `?status=${status}` : ''}`)
export const createComment = (id, anchor, text) => api(`/${id}/comments`, { body: { anchor, text } })
export const commentAction = (id, tid, action, body = {}) => api(`/${id}/comments/${tid}/${action}`, { body })
export const setSelection = (id, ref, snippet = '') => api(`/${id}/selection`, { body: { ref, snippet } })
export const clearSelection = (id) => api(`/${id}/selection`, { body: { clear: true } })
export const targetedPatch = (id, ref, ops, confirm = false) => api(`/${id}/targeted`, { body: { ref, ops, confirm } })
export const fetchArt = (id) => api(`/${id}`)

export const REVISION_EVENT = 'andromeda:art-revision'
/** Avisa al estudio de que el artefacto tiene una revisión nueva (lo hizo el agente, un deshacer…). */
export function emitRevision(art, actor, target = globalThis.window) {
  if (!target?.dispatchEvent) return false
  target.dispatchEvent(new CustomEvent(REVISION_EVENT, { detail: { id: art.id, revision: art.revision, actor: actor || null, art } }))
  return true
}

/** Vigila la revisión de un artefacto mientras el agente trabaja; al subir, trae el artefacto y lo entrega. Temporizadores inyectables. */
export function createRevisionWatcher({ aid, known, fetchRevision = getRevision, fetchFull = fetchArt, onArt, intervalMs = 1200, maxMs = 8000, timers = { set: (fn, ms) => setTimeout(fn, ms), clear: id => clearTimeout(id) } }) {
  let rev = known, running = false, handle = null, delay = intervalMs
  const tick = async () => {
    handle = null
    if (!running) return
    try {
      const r = await fetchRevision(aid)
      if (!running) return
      delay = intervalMs
      if (r && r.revision > rev) {
        const art = await fetchFull(aid)
        if (!running) return
        rev = Math.max(rev, art.revision)
        onArt(art, r.actor)
      }
    } catch { delay = Math.min(maxMs, delay * 2) }
    if (running) handle = timers.set(tick, delay)
  }
  return {
    start() { if (running) return; running = true; handle = timers.set(tick, delay) },
    stop() { running = false; if (handle != null) timers.clear(handle); handle = null },
    poke: tick,
    setKnown(r) { rev = Math.max(rev, r) },
    get running() { return running },
  }
}

/** Resaltado temporal de lo que cambió una revisión: ids de bloque / celdas / rutas con caducidad. */
export function createHighlights(ttlMs = 6000) {
  let items = new Map()
  return {
    mark(keys, now = Date.now()) { for (const k of keys || []) if (k) items.set(String(k), now + ttlMs) },
    active(now = Date.now()) { items = new Map([...items].filter(([, t]) => t > now)); return new Set(items.keys()) },
    has(k, now = Date.now()) { return (items.get(String(k)) || 0) > now },
    clear() { items = new Map() },
  }
}

/** Texto de los elementos tocados que impiden deshacer (para el aviso). */
export const conflictItems = (conflicts, max = 5) => (conflicts || []).slice(0, max).map((c) => c.change).join(', ')
