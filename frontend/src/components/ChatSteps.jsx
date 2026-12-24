/**
 * ChatSteps.jsx — UI7-STEPS: pasos de la respuesta, al estilo de Claude y Perplexity.
 *  · en vivo y sin texto aún: lista vertical (hecho ✓, en curso con brillo que recorre el texto);
 *  · al escribir o al terminar: una línea plegable «Buscó en internet, leyó 3 fuentes · 6 s ›» que despliega pasos y fuentes.
 * props: steps (array de services/chatSteps), live (bool), writing (bool), meta (metadatos del mensaje)
 */
import { For, Show, createSignal, createMemo } from 'solid-js'
import { t } from '../stores/i18n.js'
import { summaryText, totalMs, fmtSecs, worthSummary, domainOf } from '../services/chatSteps.js'
import { openExternal } from '../services/openurl.js'

const Check = () => <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="5 12.5 10 17.5 19 7" /></svg>
const Chev = () => <svg class="cs-chev" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="9 6 15 12 9 18" /></svg>

const labelOf = (s) => s.label || t(s.phase === 'queued' ? 'chat.queued' : 'phase.' + s.phase)

export default function ChatSteps(props) {
  const [open, setOpen] = createSignal(false)
  const steps = () => props.steps || []
  const sources = () => (props.meta?.web_sources || []).slice(0, 8)
  const compact = () => !props.live || props.writing
  const show = createMemo(() => (props.live ? steps().length > 0 && (!props.writing || worthSummary(steps(), {})) : (props.showPhases || worthSummary(steps(), props.meta))))
  const resumen = () => (props.live && props.writing ? labelOf(steps().filter(s => s.phase !== 'writing').at(-1) || steps()[0]) : summaryText(steps(), props.meta, t))
  return (
    <Show when={show()}>
      <div class="cs" classList={{ live: props.live, compact: compact() }} data-testid="chat-steps">
        <Show when={compact()} fallback={
          <ol class="cs-list" aria-live="polite">
            <For each={steps()}>{(s, i) => {
              const done = () => i() < steps().length - 1
              return (
                <li class="cs-step" classList={{ done: done(), now: !done() }}>
                  <span class="cs-node" aria-hidden="true"><Show when={done()}><Check /></Show></span>
                  <span class="cs-label" classList={{ shimmer: !done() }}>{labelOf(s)}</span>
                </li>
              )
            }}</For>
          </ol>}>
          <button type="button" class="cs-sum" aria-expanded={open()} onClick={() => setOpen(v => !v)}>
            <span class="cs-sum-txt" classList={{ shimmer: props.live }}>{resumen()}</span>
            <Show when={!props.live && totalMs(steps()) > 0}><span class="cs-time">· {fmtSecs(totalMs(steps()))}</span></Show>
            <Chev />
          </button>
          <div class="cs-fold" classList={{ open: open() }} inert={!open()}>
            <div class="cs-fold-in">
              <ol class="cs-list">
                <For each={steps()}>{(s) => (
                  <li class="cs-step done"><span class="cs-node" aria-hidden="true"><Check /></span>
                    <span class="cs-label">{labelOf(s)}</span>
                    <Show when={s.t1 && s.t1 - s.t0 >= 300}><span class="cs-dur">{fmtSecs(s.t1 - s.t0)}</span></Show>
                  </li>
                )}</For>
              </ol>
              <Show when={sources().length}>
                <div class="cs-sources" role="list" aria-label={t('ui7.st_sources')}>
                  <For each={sources()}>{(src, i) => (
                    <button type="button" role="listitem" class="cs-src" title={src.url} onClick={() => openExternal(src.url)}>
                      <span class="cs-src-n">{i() + 1}</span>
                      <span class="cs-src-t">{src.title || domainOf(src.url)}</span>
                      <span class="cs-src-d">{domainOf(src.url)}</span>
                    </button>
                  )}</For>
                </div>
              </Show>
            </div>
          </div>
        </Show>
      </div>
    </Show>
  )
}
