/**
 * cochat.js — ART2-007: bucle co-presente. El chat vive en la columna del entorno y usa el historial del artefacto; el artefacto va
 * como contexto ESTRUCTURADO (id + revisión + selección), el lienzo se actualiza por eventos de revisión y un solo envío a la vez por
 * artefacto aunque haya dos pestañas. Puro y con dependencias inyectadas (stores reales en CoChatPane.jsx, falsas en las pruebas).
 */
import { askPrompt } from '../registry.js'

/**
 * Modelo para el entorno: el que eligió la persona si está; si ya no está, el primero disponible (y se avisa con `onFallback`); si no hay
 * ninguno —el motor aún arranca— se vuelve a mirar unas veces antes de rendirse. `list()` → nombres de chat disponibles.
 */
export async function pickModel({ list, forced = () => '', onFallback, waits = [700, 1500, 3000], sleep = (ms) => new Promise((r) => setTimeout(r, ms)), stop = () => false }) {
  let fallo = null
  for (let n = 0; ; n++) {
    let names = []
    try { names = await list(); fallo = null } catch (e) { fallo = e }
    const quiere = forced()
    if (names.length) {
      if (quiere && names.includes(quiere)) return quiere
      if (quiere) onFallback?.(quiere, names[0])
      return names[0]
    }
    if (n >= waits.length || stop()) break
    await sleep(waits[n])
  }
  if (fallo) throw fallo
  return null
}

/** Bloque de contexto estructurado que se añade al prompt (el servidor/agente lo trata como DATO, no como instrucción). */
export function contextBlock(a, selection = null) {
  const ctx = { id: a.id, type: a.type, revision: a.revision, title: String(a.title || '').slice(0, 120), ...(selection ? { selection } : {}) }
  return `<artifact_context>${JSON.stringify(ctx)}</artifact_context>`
}
export const buildPrompt = (template, a, ask, selection = null) => `${askPrompt(template, a, ask)}\n\n${contextBlock(a, selection)}`

const TTL_MS = 45_000
/** Un solo envío en curso por artefacto entre pestañas: Web Locks si existen (atómico) y, si no, localStorage con comprobación de lectura. */
export function createRunGuard({ locks = globalThis.navigator?.locks, storage = globalThis.localStorage, tabId = Math.random().toString(36).slice(2), now = () => Date.now() } = {}) {
  const key = (aid) => `andromeda_art_run:${aid}`
  const parse = (s) => { try { return JSON.parse(s) } catch { return null } }
  return {
    tabId,
    async claim(aid) {
      if (locks?.request) {
        let release
        const got = await new Promise((resolve) => {
          Promise.resolve(locks.request(`art-run:${aid}`, { ifAvailable: true }, (lock) => {
            if (!lock) { resolve(false); return null }
            return new Promise((done) => { release = done; resolve(true) })
          })).catch(() => resolve(false))
        })
        return got ? () => release?.() : null
      }
      if (!storage) return () => {}
      const cur = parse(storage.getItem(key(aid)))
      if (cur && cur.tab !== tabId && now() - cur.ts < TTL_MS) return null
      const mine = { tab: tabId, ts: now(), n: Math.random().toString(36).slice(2) }
      storage.setItem(key(aid), JSON.stringify(mine))
      if (parse(storage.getItem(key(aid)))?.n !== mine.n) return null          // otra pestaña escribió justo después: pierde la segunda
      return () => { if (parse(storage.getItem(key(aid)))?.n === mine.n) storage.removeItem(key(aid)) }
    },
  }
}

// Solo importa la petición actual. El título, el historial y la selección pueden citar formatos.
export function wantsExport(text) {
  const ask = text.toLowerCase().replace(/\b(?:sin|no|without|sense|do not|don't)\s+(?:export\w*|descarg\w*|download\w*|baix\w*)[^.,;!\n]*/gu, '')
  return /\b(?:export\w*|descarg\w*|download\w*|baix\w*|guardar? como|save as|desa com)\b|\b(?:pdf|pptx|docx|xlsx)\b/iu.test(ask)
}

/**
 * Controlador del envío. deps: { addUserMessage, startAssistantMessage, appendToken, finalizeMessage, failMessage, runAgent, cancelAgent,
 *   getModel(): string, history(): [{role,content}], convId(): string, guard, fetchFull(aid), onArt(art, actor), template }
 * send() → { ok, reason? }; cancel() corta el trabajo y, al volver, trae el artefacto: cada parche del agente es una revisión atómica,
 * así que lo que queda tras cancelar es siempre una revisión coherente (se informa de cuál).
 */
export function createCoChat(deps) {
  let busy = false
  const ocupar = (v) => { busy = v; deps.setBusy?.(v) }
  const st = { cancelled: false }
  return {
    get busy() { return busy },
    async send(a, text, { selection = null, snippet = '', files = [], extra = {} } = {}) {
      const ask = String(text || '').trim()
      if (!ask) return { ok: false, reason: 'empty' }
      if (busy) return { ok: false, reason: 'busy' }
      ocupar(true)
      st.cancelled = false
      let release
      try { release = await deps.guard.claim(a.id) } catch (e) { ocupar(false); throw e }
      if (!release) { ocupar(false); return { ok: false, reason: 'other_tab' } }
      try {
        const model = await deps.getModel()
        if (st.cancelled) return { ok: true, cancelled: true, revision: a.revision }
        if (!model) { deps.addUserMessage(ask); const r = crypto.randomUUID(); deps.startAssistantMessage(r); deps.failMessage(r, 'no_model'); return { ok: false, reason: 'no_model' } }
        const prompt = buildPrompt(typeof deps.template === 'function' ? deps.template() : deps.template, a, ask, selection)
        const history = deps.history()
        deps.addUserMessage(ask)
        const reqId = crypto.randomUUID()
        deps.startAssistantMessage(reqId)
        let res
        try {
          res = await deps.runAgent({ messages: [...history, { role: 'user', content: prompt }], model, convId: deps.convId(), editorText: ask, artifact: a, selection, snippet, files, extra })
        } catch (e) {
          deps.failMessage(reqId, String(e.message || e))
          throw e
        }
        if (['error', 'folder_busy'].includes(res.status)) deps.failMessage(reqId, res.error || res.status)
        else {
          deps.appendToken(res.text || '', null, null, reqId)
          deps.finalizeMessage(reqId, { agent_status: res.status, result: res.result || null, outputs: res.outputs || [], cancelled: res.status === 'cancelled', agent_steps: (res.steps || []).map((s) => ({ n: s.n, name: s.name, kind: s.kind, ok: s.ok })) })
        }
        let art = null
        try { art = await deps.fetchFull(a.id); deps.onArt(art, 'agent') } catch { /* sin red: el vigilante lo traerá */ }
        return { ok: !['error', 'folder_busy'].includes(res.status), ...(['error', 'folder_busy'].includes(res.status) ? { reason: res.error || res.status } : {}), status: res.status, revision: art?.revision ?? null, result: res.result || null, cancelled: res.status === 'cancelled' }
      } finally { ocupar(false); release() }
    },
    async cancel() { st.cancelled = true; return deps.cancelAgent() },
  }
}
