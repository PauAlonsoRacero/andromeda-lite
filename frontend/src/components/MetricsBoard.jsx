/**
 * MetricsBoard.jsx — Rejilla de gráficos de un grupo del registro (rendimiento o GPU).
 * Cada gráfico pide sus datos a /api/metrics/query; sin datos lo dice (nunca un cero inventado) y con pocas muestras avisa.
 * Lo secundario (umbrales, tabla, copiar, ocultar) vive en el menú «···» de cada gráfico.
 * Accesible: resumen de texto, alternativa en tabla y el estado no depende solo del color.
 */
import { For, Show, createResource, createSignal, createEffect } from 'solid-js'
import axios from 'axios'
import { TimeLines } from './charts/TimeChart.jsx'
import { metricsRange, metricsThresholds, setMetricsThresholds, metricsHidden, setMetricsHidden } from '../stores/settings.js'
import { playSound } from '../services/sound.js'
import { copyElementAsImage } from '../services/exportimage.js'
import { effectiveThresholds, parseThresholds, shouldNotify, visibleWidgets, toggleHidden } from '../widgets/alerts.js'
import { notifyMetric } from './AlertsWidget.jsx'
import { widgetsFor, thresholdState, formatValue, summarize } from '../widgets/registry.js'
import { t } from '../stores/i18n.js'
import { hwTick } from './HardwareLive.jsx'
import ItemMenu from './ItemMenu.jsx'
import { toast } from './Toaster.jsx'

const STATE_COLOR = { warn: 'var(--amber)', bad: 'var(--red)' }
const STATE_MARK = { warn: '▲', bad: '■' }                      // forma distinta: no solo color; en estado normal no se marca nada
const _lastAlert = {}                                          // id → instante del último aviso (enfriamiento)

async function fetchMetric(metric, range) {
  return (await axios.get('/api/metrics/query', { params: { metric, range } })).data
}

function Widget(props) {
  const base = props.w
  const w = { ...base, get thresholds() { return effectiveThresholds(base, metricsThresholds()) } }
  const [asTable, setAsTable] = createSignal(false)
  const [editing, setEditing] = createSignal(false)
  const [formErr, setFormErr] = createSignal('')
  const [menu, setMenu] = createSignal(null)
  const live = w.metrics[0].startsWith('gpu') || w.metrics[0] === 'vram_used_pct'
  const [data] = createResource(() => [metricsRange(), live ? hwTick() : props.tick], async ([range]) => {
    try { return { ok: true, list: await Promise.all(w.metrics.map(m => fetchMetric(m, range))) } }
    catch { return { ok: false, list: [] } }
  })
  let card
  const now = () => data.latest                                 // al refrescar se conserva lo anterior: la página no parpadea
  const first = () => now()?.list?.[0]
  const series = () => first()?.series || []
  const unit = () => first()?.unit || ''
  const headline = () => first()?.meta?.total ?? null           // del periodo completo, no del último punto
  const state = () => thresholdState(headline(), w.thresholds)
  const title = () => t(`mx.w.${w.id}.t`)
  let _prev = 'none'
  createEffect(() => {
    const s = state()
    if (shouldNotify(_prev, s, _lastAlert[w.id])) {
      _lastAlert[w.id] = Date.now()
      playSound('warning')
      notifyMetric(title(), formatValue(headline(), unit()))
    }
    if (s !== 'none') _prev = s
  })
  function saveThresholds(e) {
    e.preventDefault()
    const f = new FormData(e.currentTarget)
    const r = parseThresholds(f.get('warn'), f.get('bad'), base.thresholds.dir)
    if (r.error) { setFormErr(t(`mx.al.err_${r.error}`)); return }
    setFormErr(''); setMetricsThresholds({ ...metricsThresholds(), [w.id]: r.th }); setEditing(false)
  }
  function resetThresholds() {
    const { [w.id]: _gone, ...rest } = metricsThresholds()
    setMetricsThresholds(rest); setEditing(false); setFormErr('')
  }
  async function copy() {
    try { toast.success(await copyElementAsImage(card, title()) === 'copied' ? t('mx.img.copied') : t('mx.img.downloaded')) }
    catch { toast.error(t('mx.img.failed')) }
  }
  const items = () => [
    ...(series().length ? [{ id: 'table', label: asTable() ? t('mx.chart') : t('mx.table') }, { id: 'copy', label: t('mx.img.copy') }] : []),
    ...(base.thresholds ? [{ id: 'th', label: t('mx.al.edit') }] : []),
    { id: 'hide', label: t('an.hide') },
  ]
  function pick(id) {
    setMenu(null)
    if (id === 'table') setAsTable(!asTable())
    else if (id === 'copy') copy()
    else if (id === 'th') setEditing(true)
    else setMetricsHidden(toggleHidden(metricsHidden(), props.template, w.id))
  }

  return (
    <section ref={card} class={`mx-card mx-${w.size}`} aria-label={title()}>
      <header class="mx-head">
        <h3 class="mx-title">{title()}</h3>
        <button class="mx-more" data-no-export aria-label={`${t('an.options')}: ${title()}`} aria-haspopup="menu" aria-expanded={!!menu()}
          onClick={e => setMenu(menu() ? null : e.currentTarget)}>···</button>
        <Show when={menu()}><ItemMenu anchor={menu()} items={items()} label={title()} placement="bottom-end" onPick={pick} onClose={() => setMenu(null)} /></Show>
      </header>
      <Show when={editing()}>
        <form class="al-form" onSubmit={saveThresholds} data-no-export>
          <label>{t('mx.al.warn')}<input name="warn" inputmode="decimal" value={String(w.thresholds.warn)} /></label>
          <label>{t('mx.al.bad')}<input name="bad" inputmode="decimal" value={String(w.thresholds.bad)} /></label>
          <button class="btn btn-sm btn-primary" type="submit">{t('mx.al.save')}</button>
          <button class="btn btn-sm btn-ghost" type="button" onClick={resetThresholds}>{t('mx.al.reset')}</button>
          <Show when={formErr()}><span class="al-err" role="alert">{formErr()}</span></Show>
          <span class="al-hint">{base.thresholds.dir === 'down' ? t('mx.al.hint_down') : t('mx.al.hint_up')}</span>
        </form>
      </Show>
      <Show when={now()} fallback={<div class="mx-skel" aria-busy="true" />}>
        <Show when={now().ok} fallback={<div class="mx-empty">{t('mx.error')}</div>}>
          <Show when={series().length > 0} fallback={<div class="mx-empty">{t('mx.empty')}</div>}>
            <p class="sr-only">{summarize(title(), series(), unit(), state())}</p>
            <Show when={w.chart !== 'stacked'}>
              <div class="mx-value">{formatValue(headline(), unit())}
                <Show when={STATE_MARK[state()]}><span class="mx-state" style={{ color: STATE_COLOR[state()] }} aria-hidden="true">{STATE_MARK[state()]}</span></Show>
              </div>
            </Show>
            <Show when={!asTable()} fallback={
              <div class="mx-tablewrap"><table class="mx-table">
                <thead><tr><th scope="col">{t('mx.time')}</th><For each={now().list}>{(m, i) => <th scope="col">{now().list.length > 1 ? t(i() ? 'mx.out' : 'mx.in') : title()}</th>}</For></tr></thead>
                <tbody><For each={series().slice(-24)}>{(p) => (
                  <tr><td>{new Date(p.t * 1000).toLocaleString()}</td><For each={now().list}>{m => <td>{formatValue(m.series.find(q => q.t === p.t)?.v, m.unit)}</td>}</For></tr>
                )}</For></tbody>
              </table></div>
            }>
              <Show when={w.chart !== 'kpi'}>
                <TimeLines height={w.chart === 'stacked' ? 140 : 96} label={title()} format={v => formatValue(v, unit())}
                  series={now().list.map((m, i) => ({ label: t(i ? 'mx.out' : 'mx.in'), points: m.series }))} />
              </Show>
            </Show>
            <Show when={first().meta.low_sample}><span class="mx-low">{t('mx.low')}</span></Show>
          </Show>
        </Show>
      </Show>
    </section>
  )
}

export default function MetricsBoard(props) {
  const all = () => widgetsFor(props.template, 'lite')
  const list = () => visibleWidgets(all(), metricsHidden(), props.template)
  const showAll = () => { const { [props.template]: _gone, ...rest } = metricsHidden(); setMetricsHidden(rest) }
  return (
    <div class="mx-board">
      <div class="mx-grid"><For each={list()}>{(w) => <Widget w={w} template={props.template} tick={props.tick} />}</For></div>
      <Show when={list().length < all().length}>
        <button class="mx-link" onClick={showAll}>{t('an.show_hidden').replace('{n}', all().length - list().length)}</button>
      </Show>
    </div>
  )
}
