/**
 * generate.js — lo que se pide en un entorno se hace en el artefacto: POST /api/art2/{id}/generate y sus eventos (phase, delta, text y un
 * solo done | error). Cerrar la conexión cancela y no queda nada a medias. Sin DOM ni Solid: se prueba con `node --test`.
 */

/** Trocea un flujo SSE en eventos JSON; tolera cortes en cualquier punto (también a mitad de una letra). */
export async function* readEvents(stream) {
  const reader = stream.getReader(), dec = new TextDecoder()
  let buf = ''
  try {
    for (;;) {
      const { done, value } = await reader.read()
      buf += done ? dec.decode() : dec.decode(value, { stream: true })
      const parts = buf.split('\n\n')
      buf = done ? '' : parts.pop()
      for (const p of parts) {
        const data = p.split('\n').filter((l) => l.startsWith('data:')).map((l) => l.slice(5).trim()).join('')
        if (data) yield JSON.parse(data)
      }
      if (done) return
    }
  } finally { reader.cancel().catch(() => {}) }
}

/** Pide el cambio. `onEvent` recibe cada evento; devuelve el último (done | error). Un corte sin final también es un error. */
export async function requestChange(aid, body, { signal, onEvent, fetchFn = fetch } = {}) {
  const r = await fetchFn(`/api/art2/${encodeURIComponent(aid)}/generate`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal })
  if (!r.ok) {
    const d = await r.json().catch(() => ({}))
    return { type: 'error', code: r.status === 429 ? 'rate' : 'http', detail: typeof d.detail === 'string' ? d.detail : `HTTP ${r.status}` }
  }
  let last = null
  for await (const ev of readEvents(r.body)) { last = ev; onEvent?.(ev) }
  return ['done', 'error'].includes(last?.type) ? last : { type: 'error', code: 'model', detail: '' }
}

/** Estado de la tarea para pintarlo: {status, phase, attempt, mode, chars, text}. */
export const IDLE = Object.freeze({ status: 'idle', phase: '', attempt: 1, mode: '', chars: 0, text: '', parts: [], total: 0 })
export function reduceRun(s, ev) {
  if (ev.type === 'phase') return { ...s, status: 'running', phase: ev.phase, attempt: ev.attempt || 1, mode: ev.mode || s.mode, chars: 0 }
  if (ev.type === 'delta') return { ...s, chars: ev.n }
  if (ev.type === 'text') return { ...s, text: ev.text }
  if (ev.type === 'artifact.section_ready') return { ...s, total: ev.total || s.total, ready: ev.done, parts: [...s.parts.filter((x) => x.n !== ev.n), ev].sort((a, b) => a.n - b.n) }
  return s
}

/** El sello de la revisión previa a guardar: qué se ha mirado y qué se ha corregido; '' si no había con qué dibujar. */
export function sealLine(c, tr) {
  if (!c?.pages) return ''
  const fixed = c.fixed ? ` · ${tr('gen.seal_fixed', { n: c.fixed })}` : ''
  return tr(c.ok ? 'gen.seal_ok' : 'gen.seal_left', { n: c.pages, left: c.left?.[0] || '' }) + fixed
}

const COUNTS = ['slides', 'blocks', 'rows', 'cells', 'widgets', 'boards', 'layers', 'notes', 'texts', 'restyled']
/** Qué ha pasado, en palabras: [frase, ...avisos]. `tr(clave, vars)` traduce. */
export function resultLines(res, tr) {
  if (!res) return []
  if (res.type === 'error' || res.code) {
    const known = ['busy', 'conflict', 'no_result', 'too_big', 'mcp_source', 'bad_source', 'no_layers', 'model', 'rate', 'not_there', 'in_use', 'bad_file', 'no_sources', 'ungrounded']
    return [tr(`gen.err_${known.includes(res.code) ? res.code : 'model'}`), ...(res.detail ? [res.detail] : [])]
  }
  if (!res.changed) return []
  const key = COUNTS.find((k) => res.counts?.[k])
  const what = key ? tr(`gen.n_${key}`, { n: res.counts[key] }) : ''
  const head = tr(res.counts?.removed ? 'gen.done_removed' : res.mode === 'edit' ? 'gen.done_edit' : 'gen.done_create') + (what ? ` · ${what}` : '')
  const seal = sealLine(res.check, tr)
  return [head, ...(seal ? [seal] : []), ...(res.notes || []).map((n) => tr(`gen.note_${n.code}`, { n: n.n ?? '', file: n.detail ?? '' }))]
}

/** «Expórtalo a PDF» no cambia nada: se ofrecen las descargas en lugar de llamar al modelo. */
export function exportOnly(text) {
  const s = String(text || '').trim()
  return s.length < 90 && /^(?:por favor[, ]*|please[, ]*)?(?:(?:me |lo |la |pu?edes |can you )*)(?:exp[oó]rt|desc[aà]rreg|desc[aá]rg|download|baix|guard\S* como|save (?:it )?as)/iu.test(s)
    && !/\b(?:crea|añade|cambia|haz|create|add|change|make|crear|afegeix|canvia)\b/iu.test(s)
}
