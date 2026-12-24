// contextView.js — lo que enseña «Contexto» en Code: cuánta ventana usó la última petición y en qué. Solo cifras del servidor (evento
// `context`); sin ellas no se enseña ningún porcentaje. Puro, probado con node --test.

/** Medida de la conversación: la de la tarea en marcha o, si no, la que quedó guardada en su última respuesta. */
export function lastContext(messages, live) {
  if (live?.num_ctx > 0 && live.used > 0) return live
  for (let i = (messages || []).length - 1; i >= 0; i--) {
    const c = messages[i]?.metadata?.agent_context
    if (c?.num_ctx > 0 && c.used > 0) return c
  }
  return null
}

const GROUP = { system: 'instrucciones', instructions: 'instrucciones', symbol_map: 'instrucciones', memory_index: 'memoria', skills: 'skills', tools: 'herramientas', retrieved: 'rag', history: 'historial', turn: 'historial' }

/** { used, total, pct, reserve, free, parts: [{key, tokens, pct}] } o null. Lo que no encaja en un grupo conocido no se inventa: se omite. */
export function contextView(c) {
  if (!c) return null
  const total = c.num_ctx, by = new Map()
  for (const l of c.layers || []) {
    const key = GROUP[l.name]
    if (key && l.tokens > 0) by.set(key, (by.get(key) || 0) + l.tokens)
  }
  const pct = (n) => Math.min(100, (n / total) * 100)
  return { used: c.used, total, pct: Math.round(pct(c.used)), reserve: Math.max(0, c.reserve || 0), free: Math.max(0, c.free ?? total - c.used - (c.reserve || 0)),
    parts: [...by].map(([key, tokens]) => ({ key, tokens, pct: pct(tokens) })).sort((a, b) => b.tokens - a.tokens) }
}

const FILES = { read_file: 'read', read_document: 'read', leer_documento: 'read', read_image: 'read', write_file: 'write', edit_file: 'write', create_document: 'write', edit_document: 'write' }

/** Archivos que la conversación ha leído o cambiado, el más reciente primero: [{path, changed}] */
export function contextFiles(messages, liveSteps = [], max = 40) {
  const seen = new Map()
  const steps = [...(messages || []).flatMap(m => m?.metadata?.agent_steps || []), ...(liveSteps || [])]
  for (const s of steps) {
    const op = FILES[s?.name], path = s?.args?.path || s?.args?.file
    if (!op || s.ok === false || typeof path !== 'string' || !path) continue
    const changed = op === 'write' || !!seen.get(path)?.changed
    seen.delete(path)
    seen.set(path, { path, changed })
  }
  return [...seen.values()].reverse().slice(0, max)
}
