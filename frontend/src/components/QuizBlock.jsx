/**
 * QuizBlock.jsx — Cuestionario y flashcards interactivos (```quiz / ```flashcards).
 * Corrección local; nada se envía a ningún sitio.
 */
import { For, Show, createSignal, createMemo } from 'solid-js'
import { t } from '../stores/i18n.js'
import { gradeQuiz } from '../services/quizspec.js'

export function Quiz(props) {
  const [picks, setPicks] = createSignal({})
  const g = createMemo(() => gradeQuiz(props.spec, picks()))
  const elegir = (qi, oi) => { if (picks()[qi] === undefined) setPicks({ ...picks(), [qi]: oi }) }
  const letra = (i) => String.fromCharCode(65 + i)
  return (
    <section class="quiz-block" aria-label={props.spec.title || t('quiz.title')}>
      <header class="quiz-head">
        <strong>{props.spec.title || t('quiz.title')}</strong>
        <span class="quiz-progress" aria-live="polite">{g().answered}/{g().total}</span>
      </header>
      <For each={props.spec.questions}>
        {(q, qi) => {
          const hecho = () => picks()[qi()] !== undefined
          return (
            <div class="quiz-q">
              <p class="quiz-text"><span class="quiz-n">{qi() + 1}.</span> {q.q}</p>
              <div class="quiz-opts" role="group" aria-label={q.q}>
                <For each={q.options}>
                  {(o, oi) => {
                    const estado = () => !hecho() ? '' : oi() === q.answer ? 'ok' : picks()[qi()] === oi() ? 'bad' : ''
                    return (
                      <button type="button" class={`quiz-opt ${estado()}`} disabled={hecho()} aria-pressed={picks()[qi()] === oi()}
                        onClick={() => elegir(qi(), oi())}>
                        <span class="quiz-letter">{letra(oi())}</span>
                        <span class="quiz-label">{o}</span>
                        <Show when={estado() === 'ok'}><span class="quiz-mark" aria-label={t('quiz.correct')}>✓</span></Show>
                        <Show when={estado() === 'bad'}><span class="quiz-mark" aria-label={t('quiz.wrong')}>✗</span></Show>
                      </button>
                    )
                  }}
                </For>
              </div>
              <Show when={hecho()}>
                <p class={`quiz-feedback ${g().per[qi()].ok ? 'ok' : 'bad'}`} role="status">
                  <strong>{g().per[qi()].ok ? t('quiz.correct') : `${t('quiz.wrong')} ${t('quiz.answer_was')} ${letra(q.answer)}.`}</strong>
                  <Show when={q.explanation}> {q.explanation}</Show>
                </p>
              </Show>
            </div>
          )
        }}
      </For>
      <Show when={g().done}>
        <footer class="quiz-score" role="status">
          <strong>{t('quiz.score').replace('{n}', g().correct).replace('{m}', g().total)}</strong>
          <button type="button" class="btn btn-ghost" onClick={() => setPicks({})}>{t('quiz.retry')}</button>
        </footer>
      </Show>
    </section>
  )
}

export function Flashcards(props) {
  const [i, setI] = createSignal(0)
  const [flip, setFlip] = createSignal(false)
  const [known, setKnown] = createSignal({})
  const n = () => props.spec.cards.length
  const card = () => props.spec.cards[i()]
  const ir = (d) => { setFlip(false); setI((i() + d + n()) % n()) }
  const marcar = (v) => { setKnown({ ...known(), [i()]: v }); if (i() < n() - 1) ir(1); else setFlip(false) }
  const dominadas = () => Object.values(known()).filter(Boolean).length
  return (
    <section class="quiz-block fc-block" aria-label={props.spec.title || t('fc.title')}>
      <header class="quiz-head">
        <strong>{props.spec.title || t('fc.title')}</strong>
        <span class="quiz-progress" aria-live="polite">{i() + 1} / {n()} · {t('fc.known_count').replace('{n}', dominadas())}</span>
      </header>
      <button type="button" class={`fc-card ${flip() ? 'flip' : ''}`} onClick={() => setFlip(!flip())}
        aria-label={flip() ? t('fc.show_front') : t('fc.flip')}>
        <span class="fc-side">{flip() ? t('fc.back') : t('fc.front')}</span>
        <span class="fc-text">{flip() ? card().back : card().front}</span>
        <span class="fc-hint">{t('fc.flip')}</span>
      </button>
      <div class="fc-actions">
        <button type="button" class="btn btn-ghost" onClick={() => ir(-1)} aria-label={t('fc.prev')}>←</button>
        <button type="button" class="btn btn-ghost" disabled={!flip()} onClick={() => marcar(false)}>{t('fc.review')}</button>
        <button type="button" class="btn btn-ghost" disabled={!flip()} onClick={() => marcar(true)}>{t('fc.known')}</button>
        <button type="button" class="btn btn-ghost" onClick={() => ir(1)} aria-label={t('fc.next')}>→</button>
      </div>
    </section>
  )
}
