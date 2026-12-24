/**
 * AnalyticsOverview.jsx — Portada de Analíticas: cuatro cifras que además eligen lo que dibuja el gráfico, y las tablas de modelos y
 * herramientas. Los datos llegan de /api/metrics/summary (lo guardado en disco), ya con el mismo periodo para todo.
 */
import { For, Show, createSignal } from 'solid-js'
import { formatValue } from '../widgets/registry.js'
import { delta, topRows } from '../widgets/timechart.js'
import { PeriodBars } from './charts/TimeChart.jsx'
import RecapCard from './RecapCard.jsx'
import { t } from '../stores/i18n.js'

/** «+12 %» frente al periodo anterior; nada si no hay con qué comparar. */
export function Delta(props) {
  const d = () => delta(props.now, props.before, props.better, props.points)
  return <Show when={d()}><span class={`an-delta ${d().tone}`} title={t('an.vs_before')}>{d().text}</span></Show>
}

export function Figures(props) {
  return (
    <dl class="an-figs an-card">
      <For each={props.items}>{f => <div><dt>{f.label}{f.help}</dt><dd data-testid={f.id && `an-${f.id}`}>{f.value}</dd>{f.delta}</div>}</For>
    </dl>
  )
}

/** Lista con barra fina bajo cada nombre. rows = [{name, value, detail}] */
export function BarList(props) {
  const d = () => topRows(props.rows, r => r.value, props.max)
  return (
    <section class="an-block an-card">
      <h2>{props.title}</h2>
      <ul class="an-list">
        <For each={d().rows}>{r => (
          <li><span class="an-name" title={r.name}>{r.name}</span><span class="an-val">{r.detail}</span>
            <span class="an-track" aria-hidden="true"><i style={{ width: `${r.pct}%` }} /></span></li>
        )}</For>
        <Show when={d().rest}><li class="an-rest"><span class="an-name">{t('an.others').replace('{n}', d().rest)}</span></li></Show>
      </ul>
    </section>
  )
}

/** Tabla con la primera columna a la izquierda y las cifras a la derecha. Enseña las `max` primeras; el resto se abre con un botón. */
function DataTable(props) {
  const [all, setAll] = createSignal(false)
  const max = 6
  const rows = () => (all() ? props.rows : props.rows.slice(0, max))
  return (
    <section class="an-block an-card">
      <h2>{props.title}</h2>
      <table class="an-table">
        <thead><tr><For each={props.head}>{h => <th scope="col">{h}</th>}</For></tr></thead>
        <tbody><For each={rows()}>{r => <tr><For each={r}>{(c, i) => <td title={i() ? undefined : c}>{c}</td>}</For></tr>}</For></tbody>
      </table>
      <Show when={props.rows.length > max && !all()}>
        <button class="an-link" onClick={() => setAll(true)}>{t('an.others').replace('{n}', props.rows.length - max)}</button>
      </Show>
    </section>
  )
}

// id, etiqueta, dato del total, dato de cada barra, unidad, si conviene que suba (1) o baje (−1)
const METRICS = [
  { id: 'turns', label: 'an.turns', key: 'turns', unit: 'n', better: 0 },
  { id: 'success', label: 'an.success_pct', key: 'success_pct', unit: '%', better: 1 },
  { id: 'p50', label: 'an.typical', key: 'p50_ms', unit: 'ms', better: -1 },
  { id: 'speed', label: 'mx.w.tok_per_s.t', key: 'tok_per_s', unit: 'tok/s', better: 1 },
]

export default function AnalyticsOverview(props) {
  const [recap, setRecap] = createSignal(false)            // el resumen de conversaciones solo se calcula si se abre
  const [sel, setSel] = createSignal(METRICS[0])
  const s = () => props.data
  const tot = () => s().totals
  const models = () => s().models.map(m => [m.model, m.calls, formatValue(m.tokens_out, 'tokens'), formatValue(m.tok_per_s, 'tok/s')])
  const tools = () => s().tools.filter(x => x.calls).map(x => [x.tool, x.calls, x.errors, formatValue(x.p50, 'ms')])
  return (
    <>
      <section class="an-card an-main">
        <div class="an-metrics" role="group" aria-label={t('an.activity')}>
          <For each={METRICS}>{m => (
            <button aria-pressed={sel() === m} onClick={() => setSel(m)}>
              <span class="an-dt">{t(m.label)}</span>
              <span class="an-dd" data-testid={`an-${m.id}`}>{formatValue(tot()[m.key], m.unit)}</span>
              <Delta now={tot()[m.key]} before={s().previous?.[m.key]} better={m.better} points={m.unit === '%'} />
            </button>
          )}</For>
        </div>
        <div class="an-plot">
          <Show when={tot().turns || tot()[sel().key]} fallback={<p class="mx-empty">{t('an.no_activity')}</p>}>
            <PeriodBars points={s().series} bucket={s().bucket} field={sel().key} name={t(sel().label)} format={v => formatValue(v, sel().unit)}
              errors={sel().id === 'turns'} max={sel().unit === '%' ? 100 : 0}
              label={`${t(sel().label)}: ${formatValue(tot()[sel().key], sel().unit)}${tot().errors ? `, ${tot().errors} ${t('an.failed')}` : ''}`} />
            <Show when={sel().id === 'turns' && tot().errors}>
              <div class="tc-legend"><span><i class="tc-c1" />{t('an.turns')}</span><span><i class="tc-bad" />{t('an.failed')}</span></div>
            </Show>
            <Show when={s().capped}><p class="mx-note">{t('an.capped')}</p></Show>
          </Show>
        </div>
      </section>
      <Show when={models().length || tools().length}>
        <div class="an-two">
          <Show when={models().length}><DataTable title={t('an.models')} head={[t('an.model'), t('an.calls'), 'Tokens', t('mx.w.tok_per_s.t')]} rows={models()} /></Show>
          <Show when={tools().length}><DataTable title={t('mx.wf.tools')} head={[t('an.tool'), t('an.uses'), t('an.failed'), t('an.time')]} rows={tools()} /></Show>
        </div>
      </Show>
      <details class="an-more an-card" onToggle={e => e.currentTarget.open && setRecap(true)}><summary>{t('mx.rc.title')}</summary><Show when={recap()}><RecapCard /></Show></details>
    </>
  )
}
