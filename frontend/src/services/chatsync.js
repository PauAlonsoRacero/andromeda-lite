/**
 * chatsync.js — Guardado INCREMENTAL de conversaciones contra /api/chats/{id} (3-dic, hallazgos 1.2/1.3).
 *
 * Antes: cada guardado enviaba TODAS las conversaciones (recortadas a 100 / 12 MB) a PUT /api/uistate/andromeda_conversations y el
 * backend (`replace_all`) BORRABA de SQLite lo que el cliente no enviaba. Ahora:
 *   · solo se envía por PUT /api/chats/{id} la conversación que cambió (el backend ya compara mensajes por hash);
 *   · solo se borra (DELETE) lo que el usuario quitó y que ya estaba sincronizado; nunca se borra por recorte ni por lista corta;
 *   · localStorage queda como caché pequeña (`cacheSlice`): lo reciente dentro de un presupuesto de bytes.
 * Puro (sin DOM): `fetchFn` y los temporizadores se inyectan. Probado con node --test.
 */

/** Qué hay que enviar: conversaciones nuevas o cambiadas (otra referencia que la ya sincronizada) y las quitadas (borrado explícito). */
export function planSync(convs, synced, pendingDeletes = null) {
  const list = Array.isArray(convs) ? convs : []
  const ids = new Set()
  const upserts = []
  for (const c of list) {
    if (!c || typeof c.id !== 'string' || !c.id) continue
    ids.add(c.id)
    if (c.incognito) continue                       // incógnito: nada en disco (el backend también lo descarta)
    if (c._stub) continue                           // resumen sin mensajes (hidratación perezosa): enviarlo VACIARÍA la conversación del backend
    if (synced.get(c.id) !== c) upserts.push(c)
  }
  const deletes = []
  for (const id of synced.keys()) if (!ids.has(id)) deletes.push(id)
  if (pendingDeletes) for (const id of pendingDeletes) if (!ids.has(id) && !deletes.includes(id)) deletes.push(id)   // borrados explícitos del usuario aunque aún no se supiera que estaban en el backend
  return { upserts, deletes }
}

/** Mezcla lo que hay en memoria/caché local con lo leído del backend (por id, sin reemplazar): gana la más reciente (`updatedAt`), el empate es del backend;
 * lo que solo existe en local (creado antes de que respondiera el backend, o caché con chats que el backend no tiene) se conserva y se subirá. */
export const isStub = (c) => !!(c && c._stub)

/** Resumen del backend (`summary: true`, sin mensajes) → marcador local `_stub` + `messageCount`; los completos pasan tal cual (backend antiguo). */
export function toStub(c) {
  if (!c || c.summary !== true) return c
  const { summary: _s, messages: _m, ...rest } = c
  return { ...rest, messages: [], _stub: true }
}

export function mergeConversations(local, remote) {
  const loc = Array.isArray(local) ? local : []
  const rem = Array.isArray(remote) ? remote : []
  const stamp = (c) => Date.parse((c && (c.updatedAt || c.createdAt)) || '') || 0
  const locById = new Map(); for (const c of loc) if (c && typeof c.id === 'string') locById.set(c.id, c)
  const remIds = new Set()
  // Un resumen remoto (_stub) no trae mensajes: si lo local está completo y no es más viejo, gana lo local (empate incluido).
  const out = rem.map((r) => { remIds.add(r && r.id); const l = locById.get(r && r.id); return l && (stamp(l) > stamp(r) || (isStub(r) && !isStub(l) && stamp(l) === stamp(r))) ? l : r })
  const onlyLocal = loc.filter((c) => c && typeof c.id === 'string' && !remIds.has(c.id))
  return { merged: [...onlyLocal, ...out], fromRemote: out.filter((c) => !locById.has(c && c.id) || locById.get(c.id) !== c) }
}

/** Caché pequeña para localStorage: las primeras (más recientes) que quepan en `maxBytes` (siempre al menos una si cabe) y un máximo de `maxCount`. */
export function cacheSlice(convs, maxBytes, maxCount = Infinity) {
  const out = []
  let size = 2
  for (const c of Array.isArray(convs) ? convs : []) {
    if (out.length >= maxCount) break
    if (c && c._stub) continue                      // los resúmenes no se cachean: la caché guarda conversaciones completas
    let s
    try { s = JSON.stringify(c) } catch { continue }
    if (size + s.length + 1 > maxBytes) { if (out.length) break; else continue }
    out.push(s); size += s.length + 1
  }
  return '[' + out.join(',') + ']'
}

const JSON_H = { 'Content-Type': 'application/json' }

export function createChatSyncer({ fetchFn = (...a) => globalThis.fetch(...a), retryMs = 15000, maxRetries = 4, setT = setTimeout, clearT = clearTimeout } = {}) {
  const synced = new Map()          // id → objeto de conversación ya guardado en el backend
  const pendingDeletes = new Set()  // borrados explícitos pendientes (DELETE tolera 404)
  let running = null, next = null, last = null, failed = 0, retryTimer = null, retries = 0, held = false

  async function putOne(c) {
    try {
      const r = await fetchFn(`/api/chats/${encodeURIComponent(c.id)}`, { method: 'PUT', headers: JSON_H, body: JSON.stringify(c) })
      if (r && r.ok) { synced.set(c.id, c); return true }
    } catch { /* red: se reintenta */ }
    return false
  }
  async function delOne(id) {
    try {
      const r = await fetchFn(`/api/chats/${encodeURIComponent(id)}`, { method: 'DELETE' })
      if (r && (r.ok || r.status === 404)) { synced.delete(id); return true }
    } catch { /* red: se reintenta */ }
    return false
  }
  async function drain() {
    await null                      // cede un turno: si no hay nada que enviar, `running = null` de abajo se ejecutaría ANTES de que `running = drain()` asigne la promesa y dejaría el guardado bloqueado para siempre
    failed = 0
    while (next) {
      const convs = next; next = null
      const { upserts, deletes } = planSync(convs, synced, pendingDeletes)
      for (const c of upserts) if (!(await putOne(c))) failed++
      for (const id of deletes) { if (await delOne(id)) pendingDeletes.delete(id); else failed++ }
    }
    running = null
    if (failed && retryMs && retries < maxRetries && last) {
      retries++
      if (retryTimer !== null) clearT(retryTimer)
      retryTimer = setT(() => { retryTimer = null; push(last) }, retryMs * retries)
    } else if (!failed) { retries = 0 }
  }
  function push(convs) {
    last = convs; next = convs
    if (!running && !held) running = drain()
    return running || Promise.resolve()
  }
  return {
    push,
    /** Marca como ya guardadas (p. ej. lo recién leído del backend): no se reenvían ni cuentan como borrables hasta que cambien. */
    markSynced(list) { for (const c of Array.isArray(list) ? list : []) if (c && typeof c.id === 'string' && !c.incognito) synced.set(c.id, c) },
    /** Antes de hidratar desde el backend no se guarda nada (una lista aún incompleta no debe borrar ni pisar): se retiene y se suelta al terminar. */
    hold() { held = true },
    release() { held = false; if (next && !running) running = drain() },
    /** El usuario quitó esta conversación: se borra en el backend aunque todavía no constara como sincronizada. */
    forget(id) { if (typeof id === 'string' && id) { pendingDeletes.add(id); synced.delete(id) } },
    isForgotten: (id) => pendingDeletes.has(id),
    syncedCount: () => synced.size,
    failedCount: () => failed,
    idle: () => running || Promise.resolve(),
  }
}
