/** Bloques enriquecidos de la respuesta: ```chart, ```quiz, ```flashcards. null = mostrar como código. */
import { parseChart } from './chartspec.js'
import { parseQuiz, parseFlashcards } from './quizspec.js'

export function parseRich(lang, text) {
  const l = String(lang || '').toLowerCase()
  const r = l === 'chart' ? parseChart(text) : l === 'quiz' ? parseQuiz(text) : l === 'flashcards' ? parseFlashcards(text) : null
  return r && r.ok ? { kind: l, spec: r.spec } : null
}
