/**
 * panel.js — lo que se crea a partir de lo abierto: resumen a dos voces, piezas interactivas y bocetos. Sin DOM ni Solid: se prueba con `node --test`.
 */
import { readEvents } from '../shared/generate.js'
import { at } from './studio.js'

export const PIECES = [['calculator', 'hash'], ['dashboard', 'chart'], ['flashcards', 'copy'], ['quiz', 'check']]
export const SKETCHES = ['auto', 'diagram', 'slide', 'app']
export const MINUTES = [2, 3, 5, 8]

/** Pide una acción. `onEvent` recibe cada paso; devuelve el último (done | error). */
export async function requestPanel(aid, body, { signal, onEvent, fetchFn = fetch } = {}) {
  const r = await fetchFn(`/api/studio${at(aid, '/panel')}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal })
  if (!r.ok) {
    const d = await r.json().catch(() => ({}))
    return { type: 'error', code: d.detail === 'no_vision' ? 'no_vision' : r.status === 429 ? 'rate' : 'http', detail: typeof d.detail === 'string' ? d.detail : `HTTP ${r.status}` }
  }
  let last = null
  for await (const ev of readEvents(r.body)) { last = ev; onEvent?.(ev) }
  return ['done', 'error'].includes(last?.type) ? last : { type: 'error', code: 'model', detail: '' }
}

/** Qué turno suena en el segundo `s`. */
export function turnAt(starts, s) {
  let k = 0
  for (let i = 0; i < (starts || []).length && starts[i] <= s + 0.05; i++) k = i
  return k
}
export const clock = (s) => `${Math.floor((s || 0) / 60)}:${String(Math.floor((s || 0) % 60)).padStart(2, '0')}`

/** Dos voces del navegador para leer el guion cuando no hay audio: las dos mejores o, con una sola, la misma con otro tono. Las que mandan el texto a un servidor no valen; sin ninguna local, null. */
export function castVoices(ranked) {
  const [a, b] = ranked.filter((x) => !x.online).map((x) => x.voice)
  return a && { A: { voice: a, pitch: 1 }, B: { voice: b || a, pitch: b ? 1 : 0.8 } }
}

/** Una frase por aviso que venga con el resultado. */
export const panelNotes = (notes, tr) => (notes || []).map((n) => tr(`st.pn_note_${n.code}`, { n: n.n }))
const ERR = { rate: 'gen.err_rate', model: 'gen.err_model', no_result: 'gen.err_no_result', bad_file: 'gen.err_bad_file', no_text: 'st.pn_err_no_text', no_vision: 'st.pn_err_no_vision', voice: 'st.pn_err_voice' }
export const panelError = (ev, tr) => (ERR[ev.code] ? tr(ERR[ev.code]) : ev.detail || tr('gen.err_model'))
export function phaseText(ev, tr) {
  if (!ev) return ''
  return ev.phase === 'voice' ? tr('st.pn_ph_voice', { n: ev.n + 1, total: ev.total }) : tr(`st.pn_ph_${ev.phase}`)
}
