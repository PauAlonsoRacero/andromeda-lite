/**
 * AnalyticsPanel.jsx — Analíticas de Andromeda: qué se ha usado, cómo va y en qué estado está el equipo.
 *
 * Un solo periodo y una sola navegación para toda la página. Las cifras salen de /api/metrics/summary, que lee lo guardado en disco
 * (chat y agente): no se ponen a cero al reiniciar. Se refresca sola cada 30 s mientras la ventana está a la vista.
 */
import { createMemo, createResource, createSignal, onCleanup, onMount, For, Match, Show, Suspense, Switch } from 'solid-js'
import axios from 'axios'
import '../styles/analytics.css'
import ComponentsHealth from './ComponentsHealth.jsx'
import AnalyticsOverview, { BarList, Delta, Figures } from './AnalyticsOverview.jsx'
import AgentWaterfall from './AgentWaterfall.jsx'
import EvalMatrix from './EvalMatrix.jsx'
import HardwareLive, { hwAvailable } from './HardwareLive.jsx'
import InfoButton from './InfoButton.jsx'
import MetricsBoard from './MetricsBoard.jsx'
import QualityPanel from './QualityPanel.jsx'
import ReportButton from './ReportButton.jsx'
import SystemLive from './SystemLive.jsx'
import { TimeLines } from './charts/TimeChart.jsx'
import { on, SYSTEM_CHANGED } from '../stores/events.js'
import { metricsRange, setMetricsRange } from '../stores/settings.js'
import { RANGES, formatValue } from '../widgets/registry.js'
import { t } from '../stores/i18n.js'

const TABS = [['summary', 'mx.t.resumen'], ['perf', 'an.perf'], ['agent', 'mx.t.agente'], ['quality', 'mx.t.calidad'], ['memory', 'an.tab_memory'], ['system', 'an.tab_system']]
const CATS = ['fact', 'preference', 'general']                      // las que crea Andromeda; las demás se enseñan con su nombre
const REFRESH_MS = 30_000

/** Pide `url` al abrir y en cada refresco; conserva lo anterior mientras llega lo nuevo. `null` = falló. */
function useData(url, tick) {
  const [d] = createResource(() => [url(), tick()], async ([u]) => { try { return (await axios.get(u)).data } catch { return null } })
  return () => d.latest
}

export default function AnalyticsPanel() {
  const [tab, setTab] = createSignal('summary')
  const [tick, setTick] = createSignal(0)
  const refresh = () => setTick(n => n + 1)
  let tabs
  onMount(() => {
    if (!RANGES.includes(metricsRange())) setMetricsRange('24h')       // antes también había 1 h y 6 h
    const timer = setInterval(() => { if (!document.hidden) refresh() }, REFRESH_MS)
    onCleanup(() => clearInterval(timer))
  })
  onCleanup(on(SYSTEM_CHANGED, refresh))
  const range = () => (RANGES.includes(metricsRange()) ? metricsRange() : '24h')
  const data = useData(() => `/api/metrics/summary?range=${range()}`, tick)

  function onKey(e) {
    const i = TABS.findIndex(([id]) => id === tab()), n = TABS.length
    const next = { ArrowRight: (i + 1) % n, ArrowLeft: (i - 1 + n) % n, Home: 0, End: n - 1 }[e.key]
    if (next === undefined) return
    e.preventDefault()
    setTab(TABS[next][0])
    tabs.children[next].focus()
  }
  const usesRange = () => tab() !== 'memory' && tab() !== 'system'

  return (
    <div class="analytics18">
      <h1 class="sr-only">{t('an.title')}</h1>{/* a la vista ya está en la barra superior */}
      <header class="an-head">
        <div class="an-tabs" role="tablist" aria-label={t('an.title')} ref={tabs} onKeyDown={onKey}>
          <For each={TABS}>{([id, key]) => (
            <button role="tab" aria-selected={tab() === id} tabindex={tab() === id ? 0 : -1} onClick={e => { setTab(id); e.currentTarget.scrollIntoView({ block: 'nearest', inline: 'nearest' }) }}>{t(key)}</button>
          )}</For>
        </div>
        <div class="an-actions">
          <Show when={usesRange()}>
            <div class="an-range" role="group" aria-label={t('mx.range')}>
              <For each={RANGES}>{r => (
                <button aria-pressed={metricsRange() === r} onClick={() => setMetricsRange(r)}>{t(`an.r.${r}`)}</button>
              )}</For>
            </div>
          </Show>
          <ReportButton range={range()} />
        </div>
      </header>
      <div class="an-body" role="tabpanel">
        {/* Aquí y no más arriba: si no, cada sección que carga por primera vez desmontaba también la cabecera */}
        <Suspense fallback={<div class="mx-skel" aria-busy="true" />}><Switch>
          <Match when={tab() === 'summary'}><Loaded data={data()}>{d => <AnalyticsOverview data={d()} />}</Loaded></Match>
          <Match when={tab() === 'perf'}>
            <Loaded data={data()}>{d => <Latency totals={d().totals} previous={d().previous} />}</Loaded>
            <MetricsBoard template="salud" tick={tick()} />
          </Match>
          <Match when={tab() === 'agent'}><div class="mx-grid"><AgentWaterfall /></div><RecentTools tick={tick()} /></Match>
          <Match when={tab() === 'quality'}>
            <div class="mx-grid"><QualityPanel /></div>
            <QualitySLO />
            <details class="an-more an-card"><summary>{t('mx.ev.title')}</summary><EvalMatrix /></details>
          </Match>
          <Match when={tab() === 'memory'}><MemoryStats tick={tick()} /></Match>
          <Match when={tab() === 'system'}>
            <div class="mx-grid"><SystemLive /><HardwareLive /></div>
            <Show when={hwAvailable()}><MetricsBoard template="hardware" tick={tick()} /></Show>
            <ComponentsHealth />
          </Match>
        </Switch></Suspense>
      </div>
    </div>
  )
}

// ── Subcomponentes ─────────────────────────────────────────────────────────

/** Hueco mientras llega la primera respuesta, aviso si falla, y después el contenido. */
function Loaded(props) {
  return (
    <Show when={props.data} fallback={<Show when={props.data === null} fallback={<div class="mx-skel" aria-busy="true" />}><p class="mx-empty">{t('mx.error')}</p></Show>}>
      {props.children}
    </Show>
  )
}

function Latency(props) {
  const f = () => props.totals
  const d = (k, better) => <Delta now={f()[k]} before={props.previous?.[k]} better={better} />
  const help = <InfoButton title={t('info.pct.title')} intro={t('info.pct.intro')} items={['p50', 'p95', 'p99', 'why'].map(k => ({ h: t(`info.pct.${k}h`), d: t(`info.pct.${k}d`) }))} />
  return (
    <Figures items={[
      { id: 'lat-p50', label: t('an.lat_p50'), value: formatValue(f().p50_ms, 'ms'), delta: d('p50_ms', -1) },
      { id: 'lat-p95', label: t('an.lat_p95'), value: formatValue(f().p95_ms, 'ms'), delta: d('p95_ms', -1), help },
      { id: 'ttft', label: t('an.ttft'), value: formatValue(f().ttft_p50_ms, 'ms'), delta: d('ttft_p50_ms', -1) },
      { id: 'tokens', label: t('an.tokens_out'), value: formatValue(f().tokens_out, 'tokens'), delta: d('tokens_out', 0) },
    ]} />
  )
}

/** Últimas herramientas que ha usado el chat por MCP en esta sesión, con el motivo si alguna falló. */
function RecentTools(props) {
  const data = useData(() => '/api/traces/metrics', () => props.tick)
  const rows = () => (data()?.tools?.recent || []).slice().reverse()
  return (
    <Show when={rows().length}>
      <section class="an-block an-card">
        <h2>{t('an.recent')}</h2>
        <ul class="an-rows">
          <For each={rows()}>{r => (
            <li><span class="an-name">{r.tool}</span>
              <span class="an-val" title={r.error || undefined}>{r.success ? formatValue(r.latency_ms, 'ms') : `■ ${r.error || t('mx.wf.s.error')}`}</span></li>
          )}</For>
        </ul>
      </section>
    </Show>
  )
}

function MemoryStats(props) {
  const mem = useData(() => '/api/memory/stats', () => props.tick)
  const cats = createMemo(() => Object.entries(mem()?.by_category || {}).map(([k, value]) => ({ name: CATS.includes(k) ? t(`an.cat.${k}`) : k, value, detail: String(value) })))
  return (
    <Loaded data={mem()}>{m => (
      <>
        <Figures items={[
          { id: 'mem', label: t('an.memories'), value: m().total ?? 0 },
          { id: 'mem-size', label: t('an.avg_size'), value: m().avg_content_chars ? `${Math.round(m().avg_content_chars)} ${t('an.chars')}` : '—' },
          { id: 'mem-hit', label: t('an.hit_rate'), value: m().search_count ? formatValue(m().search_hit_rate * 100, '%') : '—' },
          { id: 'mem-db', label: t('an.db_disk'), value: m().db_size_kb ? (m().db_size_kb >= 1024 ? `${(m().db_size_kb / 1024).toFixed(1)} MB` : `${Math.round(m().db_size_kb)} KB`) : '—' },
        ]} />
        <Show when={cats().length} fallback={<p class="mx-empty">{t('an.mem_empty')}</p>}><BarList title={t('an.by_category')} rows={cats()} /></Show>
      </>
    )}</Loaded>
  )
}

// ── Monitorización de calidad: SLO + drift en el tiempo ─────────────────────
const DIR_ICON = { improving: '▲', degrading: '▼', stable: '–' }
const DIR_COLOR = { improving: 'var(--green)', degrading: 'var(--red)', stable: 'var(--text-3)' }

function QualitySLO() {
  const [data, setData] = createSignal(null)

  async function load() {
    try {
      const r = await axios.get('/api/traces/quality/history')
      setData(r.data)
    } catch { /* noop */ }
  }
  onMount(() => {
    load()
    const id = setInterval(load, 30_000)
    onCleanup(() => clearInterval(id))
  })

  const points = () => data()?.points || []
  const asmt = () => data()?.assessment || {}
  const status = () => asmt().status || {}
  const trend = () => asmt().trend || {}
  const line = k => points().filter(p => p[k] != null).map(p => ({ t: p.t, v: p[k] }))

  return (
    <Show when={points().length > 0 && !asmt().insufficient} fallback={
      <section class="an-block an-card">
        <h2>{t('slo.title')}</h2>
        <p class="mx-empty">{asmt().insufficient
          ? t('slo.insufficient').replace('{n}', asmt().requests ?? 0).replace('{min}', asmt().min_requests ?? 20)
          : t('slo.empty')}</p>
      </section>
    }>
      <section class="an-block an-card">
        <h2>{t('slo.title')}</h2>
        <div class="an-figs">
          <SloCard label={t('slo.success')} s={status().success_rate} unit="%" tr={trend().success_rate} />
          <SloCard label={t('slo.p95')} s={status().p95_latency} unit="ms" tr={trend().p95} />
          <SloCard label={t('slo.satisfaction')} s={status().satisfaction} unit="%" tr={trend().satisfaction} />
        </div>
        <For each={[['satisfaction', 'slo.satisfaction', '%'], ['p95', 'slo.p95', 'ms']]}>{([k, label, unit]) => (
          <Show when={line(k).length > 1}>
            <h3 class="an-sub">{t(label)} · {t('slo.over_time')}</h3>
            <TimeLines height={96} label={t(label)} format={v => formatValue(v, unit)} series={[{ label: t(label), points: line(k) }]} />
          </Show>
        )}</For>
        <Show when={asmt().breaching}><p class="an-warn">⚠ {t('slo.breach_warn')}</p></Show>
      </section>
    </Show>
  )
}

function SloCard(props) {
  const ok = () => props.s?.ok
  const val = () => props.s?.value
  const color = () => ok() === false ? 'var(--red)' : ok() === true ? 'var(--green)' : 'var(--text-3)'
  return (
    <div>
      <div class="an-dt">{props.label}</div>
      <div class="an-dd">
        {val() == null ? '—'
          /* Las latencias grandes en milisegundos son ilegibles: "107683ms" no
             se lee de un vistazo, "107.7s" sí. */
          : props.unit === 'ms' && val() >= 1000 ? `${(val() / 1000).toFixed(1)} s`
          : `${Math.round(val())} ${props.unit}`}
      </div>
      <div class="an-slo">
        <span style={{ color: color() }}>{ok() === false ? `■ ${t('slo.breach')}` : ok() === true ? `● ${t('slo.ok')}` : '—'}</span>
        <Show when={props.tr}>
          <span style={{ color: DIR_COLOR[props.tr.direction] }}>
            {/* Las métricas que ya son porcentaje se comparan en PUNTOS
                porcentuales ("pp"): "+33 pp" es legible, "+510 %" era absurdo. */}
            {DIR_ICON[props.tr.direction]} {Math.abs(props.tr.change_pct)}{props.tr.unit === 'pp' ? ' pp' : ' %'}
          </span>
        </Show>
      </div>
    </div>
  )
}
