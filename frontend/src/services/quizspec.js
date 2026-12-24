/**
 * quizspec.js — Cuestionarios y flashcards declarativos (1.3).
 *
 * Bloques ```quiz y ```flashcards con JSON validado. La corrección es local y
 * determinista (sin llamar al modelo). Si el JSON no es válido, el llamador
 * muestra el bloque como código.
 *
 *   quiz:       { title?, questions: [{ q, options: [2..6], answer: 0-based|'A'.., explanation? }] }
 *   flashcards: { title?, cards: [{ front, back }] }
 */
export const QUIZ_LIMITS = { chars: 40000, title: 120, text: 600, option: 240, questions: 20, options: 6, cards: 50 }
const limpio = (s, max) => String(s ?? '').replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, ' ').trim().slice(0, max)

function leer(text) {
  if (typeof text !== 'string' || !text.trim()) return { error: 'vacío' }
  if (text.length > QUIZ_LIMITS.chars) return { error: 'demasiado grande' }
  try {
    const o = JSON.parse(text)
    return o && typeof o === 'object' && !Array.isArray(o) ? { o } : { error: 'se esperaba un objeto' }
  } catch { return { error: 'JSON no válido' } }
}

function indiceRespuesta(a, n) {
  if (Number.isInteger(a) && a >= 0 && a < n) return a
  if (typeof a === 'string' && /^[A-Fa-f]$/.test(a.trim())) {
    const i = a.trim().toUpperCase().charCodeAt(0) - 65
    return i < n ? i : -1
  }
  return -1
}

export function parseQuiz(text) {
  const { o, error } = leer(text)
  if (error) return { ok: false, error }
  if (!Array.isArray(o.questions) || o.questions.length < 1) return { ok: false, error: 'faltan preguntas' }
  if (o.questions.length > QUIZ_LIMITS.questions) return { ok: false, error: 'demasiadas preguntas' }
  const questions = []
  for (const q of o.questions) {
    if (!q || typeof q.q !== 'string' || !q.q.trim()) return { ok: false, error: 'pregunta vacía' }
    if (!Array.isArray(q.options) || q.options.length < 2 || q.options.length > QUIZ_LIMITS.options) return { ok: false, error: 'opciones no válidas' }
    const options = q.options.map(x => limpio(x, QUIZ_LIMITS.option))
    if (options.some(x => !x)) return { ok: false, error: 'opción vacía' }
    const answer = indiceRespuesta(q.answer, options.length)
    if (answer < 0) return { ok: false, error: 'respuesta correcta no válida' }
    questions.push({ q: limpio(q.q, QUIZ_LIMITS.text), options, answer, explanation: limpio(q.explanation, QUIZ_LIMITS.text) })
  }
  return { ok: true, spec: { title: limpio(o.title, QUIZ_LIMITS.title), questions } }
}

export function parseFlashcards(text) {
  const { o, error } = leer(text)
  if (error) return { ok: false, error }
  if (!Array.isArray(o.cards) || o.cards.length < 1) return { ok: false, error: 'faltan tarjetas' }
  if (o.cards.length > QUIZ_LIMITS.cards) return { ok: false, error: 'demasiadas tarjetas' }
  const cards = []
  for (const c of o.cards) {
    const front = limpio(c?.front, QUIZ_LIMITS.text), back = limpio(c?.back, QUIZ_LIMITS.text)
    if (!front || !back) return { ok: false, error: 'tarjeta incompleta' }
    cards.push({ front, back })
  }
  return { ok: true, spec: { title: limpio(o.title, QUIZ_LIMITS.title), cards } }
}

/** picks: { [índicePregunta]: índiceOpción }. */
export function gradeQuiz(spec, picks) {
  let correct = 0, answered = 0
  const per = spec.questions.map((q, i) => {
    const p = picks[i]
    if (p === undefined) return { answered: false, ok: false }
    answered++
    const ok = p === q.answer
    if (ok) correct++
    return { answered: true, ok }
  })
  return { correct, answered, total: spec.questions.length, done: answered === spec.questions.length, per }
}
