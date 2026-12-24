import test from 'node:test'
import assert from 'node:assert/strict'
import { parseChart, niceScale, layoutXY, layoutPie, fmt, chartSummary, CHART_LIMITS } from '../src/services/chartspec.js'
import { parseQuiz, parseFlashcards, gradeQuiz } from '../src/services/quizspec.js'

const J = (o) => JSON.stringify(o)
const barras = { type: 'bar', title: 'Ventas', unit: '€', labels: ['A', 'B', 'C'], series: [{ name: 'Q1', values: [10, 20, 15] }] }

test('acepta barras, líneas, circular y dispersión válidos', () => {
  assert.ok(parseChart(J(barras)).ok)
  assert.ok(parseChart(J({ ...barras, type: 'line' })).ok)
  assert.ok(parseChart(J({ type: 'pie', labels: ['x', 'y'], series: [{ values: [1, 3] }] })).ok)
  assert.ok(parseChart(J({ type: 'scatter', series: [{ points: [{ x: 1, y: 2 }, { x: 3, y: 4 }] }] })).ok)
})

test('rechaza lo que no cumple el esquema (se verá como código, no como gráfico)', () => {
  const malos = [
    '', '   ', 'no json', '[]', '"x"', J({}), J({ type: 'radar', series: [{}] }),
    J({ type: 'bar', labels: ['a'], series: [] }),
    J({ type: 'bar', labels: ['a', 'b'], series: [{ values: [1] }] }),                  // longitudes
    J({ type: 'bar', labels: ['a'], series: [{ values: ['1'] }] }),                      // no numérico
    J({ type: 'bar', labels: ['a'], series: [{ values: [null] }] }),
    J({ type: 'line', labels: ['a'], series: [{ values: [1] }] }),                       // 1 punto
    J({ type: 'pie', labels: ['a', 'b'], series: [{ values: [1, -1] }] }),
    J({ type: 'pie', labels: ['a', 'b'], series: [{ values: [0, 0] }] }),
    J({ type: 'pie', labels: ['a'], series: [{ values: [1] }, { values: [1] }] }),
    J({ type: 'scatter', series: [{ points: [{ x: 1 }] }] }),
    J({ type: 'scatter', series: [{ points: [] }] }),
  ]
  for (const m of malos) assert.equal(parseChart(m).ok, false, m)
})

test('límites: series, etiquetas, puntos y tamaño', () => {
  const muchas = Array.from({ length: CHART_LIMITS.series + 1 }, () => ({ values: [1] }))
  assert.equal(parseChart(J({ type: 'bar', labels: ['a'], series: muchas })).ok, false)
  const lab = Array.from({ length: CHART_LIMITS.labels + 1 }, (_, i) => String(i))
  assert.equal(parseChart(J({ type: 'bar', labels: lab, series: [{ values: lab.map(() => 1) }] })).ok, false)
  const pts = Array.from({ length: CHART_LIMITS.points + 1 }, (_, i) => ({ x: i, y: i }))
  assert.equal(parseChart(J({ type: 'scatter', series: [{ points: pts }] })).ok, false)
  assert.equal(parseChart(' '.repeat(CHART_LIMITS.chars + 1)).ok, false)
})

test('los textos se limpian y recortan; no hay HTML que ejecutar (se dibuja como texto)', () => {
  const r = parseChart(J({ ...barras, title: '<img src=x onerror=alert(1)>' + 'x'.repeat(500), labels: ['a\u0000b', 'c', 'd'] }))
  assert.ok(r.ok)
  assert.ok(r.spec.title.length <= CHART_LIMITS.title)
  assert.ok(!r.spec.labels[0].includes('\u0000'))
})

test('niceScale da límites redondos y marcas ordenadas', () => {
  const s = niceScale(0, 97)
  assert.equal(s.min, 0); assert.ok(s.max >= 97); assert.ok(s.ticks.length >= 3)
  for (let i = 1; i < s.ticks.length; i++) assert.ok(s.ticks[i] > s.ticks[i - 1])
  const n = niceScale(-3, 7); assert.ok(n.min <= -3 && n.max >= 7)
  const igual = niceScale(5, 5); assert.ok(igual.max > igual.min)
  assert.ok(Number.isFinite(niceScale(NaN, 1).step))
})

test('layout de barras: alturas proporcionales y dentro del lienzo', () => {
  const L = layoutXY(parseChart(J(barras)).spec, 640, 300)
  const b = L.series[0].bars
  assert.equal(b.length, 3)
  assert.ok(b[1].h > b[0].h && b[0].h < b[2].h + b[0].h)           // 20 > 10
  assert.ok(Math.abs(b[1].h / b[0].h - 2) < 1e-9)
  for (const r of b) { assert.ok(r.y >= L.plot.y - 1e-9 && r.y + r.h <= L.plot.y + L.plot.h + 1e-9) }
})

test('barras con negativos usan la línea cero', () => {
  const L = layoutXY(parseChart(J({ type: 'bar', labels: ['a', 'b'], series: [{ values: [-5, 5] }] })).spec)
  const [neg, pos] = L.series[0].bars
  assert.ok(neg.y >= L.zeroY - 1e-9)                 // la negativa cuelga bajo el cero
  assert.ok(pos.y + pos.h <= L.zeroY + 1e-9)
})

test('layout de línea y dispersión: puntos dentro del área de dibujo', () => {
  const l = layoutXY(parseChart(J({ ...barras, type: 'line' })).spec)
  assert.ok(l.series[0].d.startsWith('M'))
  for (const p of l.series[0].pts) assert.ok(p.x >= l.plot.x - 1e-9 && p.x <= l.plot.x + l.plot.w + 1e-9)
  const sc = layoutXY(parseChart(J({ type: 'scatter', series: [{ points: [{ x: 0, y: 0 }, { x: 10, y: 5 }] }] })).spec)
  for (const p of sc.series[0].pts) assert.ok(p.y >= sc.plot.y - 1e-9 && p.y <= sc.plot.y + sc.plot.h + 1e-9)
})

test('circular: porcentajes suman 100 y un solo sector es círculo completo', () => {
  const s = layoutPie(parseChart(J({ type: 'pie', labels: ['a', 'b', 'c'], series: [{ values: [1, 2, 1] }] })).spec)
  assert.ok(Math.abs(s.reduce((a, x) => a + x.pct, 0) - 100) < 1e-9)
  const uno = layoutPie(parseChart(J({ type: 'pie', labels: ['a', 'b'], series: [{ values: [5, 0] }] })).spec)
  assert.ok(uno[0].d.includes('A') && uno[1].d === '')
})

test('fmt y resumen accesible', () => {
  assert.equal(fmt(12500), '12.5k'); assert.equal(fmt(0.5), '0.5'); assert.equal(fmt(NaN), '–')
  const s = chartSummary(parseChart(J(barras)).spec)
  assert.ok(s.includes('Ventas') && s.includes('A 10€'))
})

// ── quiz / flashcards ─────────────────────────────────────────────────────
const quiz = { title: 'Redes', questions: [
  { q: '¿Capa de TCP?', options: ['Red', 'Transporte', 'Enlace'], answer: 1, explanation: 'Transporte.' },
  { q: '¿Puerto HTTPS?', options: ['80', '443'], answer: 'B' },
] }

test('quiz válido: respuesta por índice o por letra', () => {
  const r = parseQuiz(J(quiz)); assert.ok(r.ok)
  assert.equal(r.spec.questions[1].answer, 1)
})

test('quiz inválido se rechaza', () => {
  const q = (x) => J({ questions: [x] })
  assert.equal(parseQuiz(q({ q: 'a', options: ['x'], answer: 0 })).ok, false)          // 1 opción
  assert.equal(parseQuiz(q({ q: 'a', options: ['x', 'y'], answer: 2 })).ok, false)     // fuera de rango
  assert.equal(parseQuiz(q({ q: 'a', options: ['x', 'y'], answer: 'Z' })).ok, false)
  assert.equal(parseQuiz(q({ q: '', options: ['x', 'y'], answer: 0 })).ok, false)
  assert.equal(parseQuiz(q({ q: 'a', options: ['x', ''], answer: 0 })).ok, false)
  assert.equal(parseQuiz(J({ questions: [] })).ok, false)
  assert.equal(parseQuiz('basura').ok, false)
  assert.equal(parseQuiz(J({ questions: Array.from({ length: 21 }, () => quiz.questions[0]) })).ok, false)
})

test('corrección local', () => {
  const spec = parseQuiz(J(quiz)).spec
  assert.deepEqual(gradeQuiz(spec, {}), { correct: 0, answered: 0, total: 2, done: false, per: [{ answered: false, ok: false }, { answered: false, ok: false }] })
  const g = gradeQuiz(spec, { 0: 1, 1: 0 })
  assert.equal(g.correct, 1); assert.equal(g.done, true); assert.equal(g.per[1].ok, false)
  assert.equal(gradeQuiz(spec, { 0: 1, 1: 1 }).correct, 2)
})

test('flashcards', () => {
  assert.ok(parseFlashcards(J({ cards: [{ front: 'a', back: 'b' }] })).ok)
  assert.equal(parseFlashcards(J({ cards: [{ front: 'a' }] })).ok, false)
  assert.equal(parseFlashcards(J({ cards: [] })).ok, false)
  assert.equal(parseFlashcards(J({ cards: Array.from({ length: 51 }, () => ({ front: 'a', back: 'b' })) })).ok, false)
})
