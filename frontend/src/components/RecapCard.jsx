/**
 * RecapCard.jsx — «Tu resumen»: recuentos locales de tu actividad (sin modelo, sin enviar nada).
 */
import { For, Show, createResource, createSignal } from 'solid-js'
import axios from 'axios'
import { RECAP_RANGES, scaleBars, peakHour, hh, isEmptyRecap } from '../widgets/recap.js'
import { t } from '../stores/i18n.js'

export default function RecapCard() {
  const [range, setRange] = createSignal('30d')
  const [data] = createResource(range, async (r) => {
    try {
      return (await axios.get('/api/metrics/recap', { params: { range: r, tz_offset_min: new Date().getTimezoneOffset() } })).data
    } catch { return { error: true } }
  })
  const d = () => data()
  const days = () => scaleBars((d()?.per_day || []).map(x => x.n))
  const hours = () => scaleBars(d()?.per_hour)
  return (
    <section class="mx-card mx-l" aria-label={t('mx.rc.title')}>
      <header class="mx-head">
        <h3 class="mx-title">{t('mx.rc.title')}</h3>
        <div class="mx-seg" role="group" aria-label={t("mx.rc.range")}>
          <For each={RECAP_RANGES}>{(r) => <button class={range() === r ? 'on' : ''} aria-pressed={range() === r} onClick={() => setRange(r)}>{t('mx.rc.r' + r)}</button>}</For>
        </div>
      </header>
      <Show when={!data.loading} fallback={<div class="mx-skel" aria-busy="true" />}>
        <Show when={!d()?.error} fallback={<div class="mx-empty">{t('mx.error')}</div>}>
          <Show when={!isEmptyRecap(d())} fallback={<div class="mx-empty">{t('mx.rc.empty')}</div>}>
            <div class="hw-grid">
              <div class="hw-card"><div class="hw-l">{t('mx.rc.convs')}</div><div class="hw-v">{d().conversations}</div></div>
              <div class="hw-card"><div class="hw-l">{t('mx.rc.msgs')}</div><div class="hw-v">{d().messages.user}</div><div class="hw-s">{d().messages.assistant} {t('mx.rc.answers')}</div></div>
              <div class="hw-card"><div class="hw-l">{t('mx.rc.active')}</div><div class="hw-v">{d().active_days}</div><div class="hw-s">{t('mx.rc.streak')} {d().longest_streak}</div></div>
              <Show when={d().busiest_day}><div class="hw-card"><div class="hw-l">{t('mx.rc.busiest')}</div><div class="hw-v">{d().busiest_day.date}</div><div class="hw-s">{d().busiest_day.n} {t('mx.rc.msgs_short')}</div></div></Show>
            </div>
            <div class="hw-l" style="margin-top:12px">{t('mx.rc.per_day')}</div>
            <div class="rc-bars" role="img" aria-label={t('mx.rc.per_day')}>
              <For each={days()}>{(h, i) => <span title={`${d().per_day[i()].date}: ${d().per_day[i()].n}`} style={`height:${h}%`} />}</For>
            </div>
            <div class="hw-l" style="margin-top:12px">{t('mx.rc.per_hour')}{peakHour(d().per_hour) != null ? ` · ${t('mx.rc.peak')} ${hh(peakHour(d().per_hour))}` : ''}</div>
            <div class="rc-bars rc-hours" role="img" aria-label={t('mx.rc.per_hour')}>
              <For each={hours()}>{(h, i) => <span title={`${hh(i())}: ${d().per_hour[i()]}`} style={`height:${h}%`} />}</For>
            </div>
            <Show when={d().top_terms.length}>
              <div class="hw-l" style="margin-top:12px">{t('mx.rc.terms')}</div>
              <div class="rc-terms"><For each={d().top_terms}>{(x) => <span class="rc-chip">{x.term} <b>{x.n}</b></span>}</For></div>
            </Show>
            <Show when={d().models.length}>
              <div class="hw-l" style="margin-top:12px">{t('mx.rc.models')}</div>
              <For each={d().models}>{(m) => <div class="hw-s">{m.model} · {m.n}</div>}</For>
            </Show>
            <Show when={d().top_conversations.length}>
              <div class="hw-l" style="margin-top:12px">{t('mx.rc.top')}</div>
              <For each={d().top_conversations}>{(c) => <div class="hw-s">{c.title || '—'} · {c.n}</div>}</For>
            </Show>
          </Show>
        </Show>
      </Show>
      <p class="mx-note" style="margin:8px 0 0">{t('mx.rc.note')}</p>
    </section>
  )
}
