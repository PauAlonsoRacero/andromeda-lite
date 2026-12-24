import { createMemo, createSignal, For, Show } from 'solid-js'
import { conversations } from '../stores/chat.js'
import { lang, t } from '../stores/i18n.js'
import { codeActivity } from '../services/codeActivity.js'

let revealed = false

export default function CodeActivity() {
  const reveal = !revealed
  const now = new Date().getFullYear()
  const [year, setYear] = createSignal(now)
  const [selected, setSelected] = createSignal(0)
  const years = createMemo(() => {
    const values = new Set([now])
    for (const c of conversations()) {
      if (c.kind !== 'code' || c.incognito || !c.createdAt) continue
      const value = new Date(c.createdAt).getFullYear()
      if (Number.isFinite(value) && value <= now) values.add(value)
    }
    return [...values].sort((a,b) => b-a)
  })
  const data = createMemo(() => codeActivity(conversations(), year()))
  const format = createMemo(() => new Intl.DateTimeFormat(lang(), {dateStyle:'medium'}))
  const month = createMemo(() => new Intl.DateTimeFormat(lang(), {month:'short'}))
  const describe = day => format().format(day.date) + ' · ' + t('code2.sessions') + ' ' + day.count
  function navigate(event, index) {
    const step = {ArrowRight:7, ArrowLeft:-7, ArrowUp:-1, ArrowDown:1}[event.key]
    if (!step) return
    event.preventDefault()
    const next = Math.min(data().days.length - 1, Math.max(0, index + step))
    setSelected(next)
    event.currentTarget.closest('svg').querySelector('[data-day="' + next + '"]')?.focus()
  }
  return <Show when={data().total || years().length > 1}><section class="annual-code">
    <header>
      <span aria-live="polite">{t('code2.sessions')} · {data().total}</span>
      <select aria-label={t('annual.year')} value={year()} onChange={event => {
        setSelected(0)
        setYear(Number(event.currentTarget.value))
      }}>
        <For each={years()}>{y => <option value={y}>{y}</option>}</For>
      </select>
    </header>
    <Show when={data().total} fallback={<small>{t('annual.empty')}</small>}>
      <div class="annual-scroll" ref={el => {
        if (reveal && !revealed) {
          el.classList.add('annual-first')
          revealed = true
          setTimeout(() => el.classList.remove('annual-first'), 600)
        }
      }}>
        <svg width={data().columns * 14 + 24} height="119" role="grid" aria-label={t('code2.sessions') + ' ' + year()}>
          <For each={data().days.filter(d => d.date.getDate() === 1)}>{day =>
            <text x={21 + day.column * 14} y="12">{month().format(day.date)}</text>}
          </For>
          <For each={[0,1,2,3,4,5,6]}>{row =>
            <g role="row">
              <Show when={[0,2,4].includes(row)}>
                <text x="2" y={29 + row * 14}>{new Date(2024,0,1+row).toLocaleDateString(lang(),{weekday:'narrow'})}</text>
              </Show>
              <For each={data().days.filter(d => d.row === row)}>{day => {
                const index = day.index
                return <rect role="gridcell" tabindex={selected() === index ? 0 : -1}
                  style={{ '--annual-delay': Math.min(400, day.column * 8) + 'ms' }} data-day={index} data-level={day.level} x={21 + day.column * 14} y={19 + day.row * 14}
                  width="11" height="11" rx="2" aria-label={describe(day)}
                  onFocus={() => setSelected(index)} onKeyDown={event => navigate(event,index)}>
                  <title>{describe(day)}</title>
                </rect>
              }}</For>
            </g>
          }</For>
        </svg>
      </div>
      <footer>{t('annual.less')}<For each={[0,1,2,3,4]}>{n => <i data-level={n} />}</For>{t('annual.more')}</footer>
    </Show>
  </section></Show>
}
