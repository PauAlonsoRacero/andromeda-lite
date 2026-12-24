/**
 * AgentWaterfall.jsx — MLOps fase 2: cascada de un turno del agente y barras por herramienta.
 * Datos reales de /api/metrics/agent/* (solo tiempos y nombres; nunca argumentos ni resultados).
 * Sin datos → «sin datos» (no se inventa nada). Estado con forma + texto, no solo color.
 */
import { For, Show, createResource, createSignal, createMemo } from 'solid-js'
import axios from 'axios'
import { layoutSpans, describeSpan, runSummary, toolState, barWidths } from '../widgets/agent.js'
import { formatValue } from '../widgets/registry.js'
import { metricsRange } from '../stores/settings.js'
import { t } from '../stores/i18n.js'
import CopyImageButton from './CopyImageButton.jsx'
import Icon from './Icon'

const labels = () => ({ model: t('mx.wf.model'), tool: t('mx.wf.tool1'), starts: t('mx.wf.starts'), lasts: t('mx.wf.lasts'),
  ok: t('mx.wf.s.ok'), error: t('mx.wf.s.error'), denied: t('mx.wf.s.denied') })
const MARK = { ok: '●', warn: '▲', bad: '■', none: '○', error: '■', denied: '◇' }
const COLOR = { ok: 'var(--green)', warn: 'var(--amber)', bad: 'var(--red)', none: 'var(--text-3)', error: 'var(--red)', denied: 'var(--amber)' }

function Waterfall() {
  const [runs] = createResource(async () => { try { return (await axios.get('/api/metrics/agent/runs', { params: { limit: 30 } })).data.runs } catch { return null } })
  const [pick, setPick] = createSignal(null)
  const [asTable, setAsTable] = createSignal(false)
  const id = () => pick() ?? runs()?.[0]?.id
  const [run] = createResource(id, async (rid) => (rid == null ? null : (await axios.get(`/api/metrics/agent/runs/${rid}`)).data))
  const rows = createMemo(() => layoutSpans(run()?.spans || [], run()?.total_ms || 0))
  const sum = createMemo(() => runSummary(run()?.spans || [], run()?.total_ms || 0))

  return (
    <section class="mx-card mx-l" aria-label={t('mx.wf.title')}>
      <header class="mx-head">
        <h3 class="mx-title">{t('mx.wf.title')}</h3>
        <Show when={runs()?.length}>
          <select class="g-input mx-pick" aria-label={t('mx.wf.pick')} value={String(id() ?? '')} onChange={e => setPick(Number(e.currentTarget.value))}>
            <For each={runs()}>{(r) => <option value={String(r.id)}>{new Date(r.ts * 1000).toLocaleString()} · {r.steps} {t('mx.wf.steps')}{r.errors ? ` · ${r.errors} ✕` : ''}</option>}</For>
          </select>
        </Show>
      </header>
      <Show when={runs() && runs().length} fallback={<div class="mx-empty">{runs.loading ? '' : t('mx.wf.empty')}</div>}>
        <Show when={run()}>
          <p class="sr-only">{t('mx.wf.summary').replace('{total}', formatValue(sum().total, 'ms')).replace('{llm}', formatValue(sum().llm, 'ms')).replace('{tools}', formatValue(sum().tools, 'ms')).replace('{err}', String(sum().errors))}</p>
          <div class="wf-sum">
            <span>{t('mx.wf.total')}: <b>{formatValue(sum().total, 'ms')}</b></span>
            <span style="color:var(--blue)">● {t('mx.wf.model')} {formatValue(sum().llm, 'ms')}</span>
            <span style="color:var(--green)">● {t('mx.wf.tools')} {formatValue(sum().tools, 'ms')}</span>
            <Show when={sum().errors}><span style="color:var(--red)">■ {sum().errors} {t('mx.wf.errors')}</span></Show>
            <Show when={sum().denied}><span style="color:var(--amber)">◇ {sum().denied} {t('mx.wf.denied')}</span></Show>
          </div>
          <Show when={!asTable()} fallback={
            <div class="mx-tablewrap"><table class="mx-table">
              <thead><tr><th scope="col">#</th><th scope="col">{t('mx.wf.step')}</th><th scope="col">{t('mx.wf.start')}</th><th scope="col">{t('mx.wf.dur')}</th><th scope="col">{t('mx.wf.state')}</th></tr></thead>
              <tbody><For each={rows()}>{(s, i) => (
                <tr><td>{i() + 1}</td><td><Icon name={s.kind === 'llm' ? 'sparkle' : 'edit'} size={12} /> {s.name}</td><td>{formatValue(s.start_ms, 'ms')}</td><td>{formatValue(s.ms, 'ms')}</td><td>{MARK[s.state]} {t('mx.wf.s.' + s.state)}</td></tr>
              )}</For></tbody>
            </table></div>
          }>
            <ol class="wf" aria-label={t('mx.wf.title')}>
              <For each={rows()}>{(s) => (
                <li class="wf-row" title={describeSpan(s, labels())} aria-label={describeSpan(s, labels())}>
                  <span class="wf-name"><Icon name={s.kind === 'llm' ? 'sparkle' : 'edit'} size={12} /> {s.name}</span>
                  <span class="wf-lane">
                    <span class={`wf-bar wf-${s.kind} wf-${s.state}`} style={{ left: s.left + '%', width: s.width + '%' }} />
                  </span>
                  <span class="wf-ms" style={`color:${s.state === 'ok' ? 'var(--text-2)' : COLOR[s.state]}`}>{s.state !== 'ok' ? MARK[s.state] + ' ' : ''}{formatValue(s.ms, 'ms')}</span>
                </li>
              )}</For>
            </ol>
          </Show>
          <div class="mx-foot"><span /><span><CopyImageButton /> <button class="mx-link" onClick={() => setAsTable(!asTable())}>{asTable() ? t('mx.chart') : t('mx.table')}</button></span></div>
        </Show>
      </Show>
    </section>
  )
}

function ToolBars() {
  const [data] = createResource(() => metricsRange(), async (range) => {
    try { return (await axios.get('/api/metrics/agent/tools', { params: { range } })).data.tools } catch { return null }
  })
  const rows = createMemo(() => barWidths(data() || []).map(x => ({ ...x, state: toolState(x) })))
  return (
    <section class="mx-card mx-l" aria-label={t('mx.tb.title')}>
      <header class="mx-head"><h3 class="mx-title">{t('mx.tb.title')}</h3></header>
      <Show when={rows().length} fallback={<div class="mx-empty">{data.loading ? '' : t('mx.tb.empty')}</div>}>
        <table class="tb">
          <thead class="sr-only"><tr><th scope="col">{t('mx.tb.tool')}</th><th scope="col">{t('mx.tb.calls')}</th><th scope="col">{t('mx.tb.err')}</th><th scope="col">p95</th></tr></thead>
          <tbody>
            <For each={rows()}>{(r) => (
              <tr>
                <th scope="row" class="tb-name">{r.tool}</th>
                <td class="tb-bar"><span class="tb-fill" style={{ width: r.pct + '%' }} /><span class="tb-n">{r.calls}</span></td>
                <td class="tb-err" style={`color:${COLOR[r.state]}`}>{r.error_rate == null ? '—' : <>{MARK[r.state]} {r.error_rate}%</>}{r.low_sample && r.calls ? <small> {t('mx.low')}</small> : null}</td>
                <td class="tb-p95">{r.p95 == null ? '—' : formatValue(r.p95, 'ms')}</td>
              </tr>
            )}</For>
          </tbody>
        </table>
      </Show>
    </section>
  )
}

export default function AgentWaterfall() {
  return <><Waterfall /><ToolBars /></>
}
