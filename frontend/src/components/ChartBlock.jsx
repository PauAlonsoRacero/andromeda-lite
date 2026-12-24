/**
 * ChartBlock.jsx — Dibuja un gráfico declarativo (```chart) como SVG propio.
 * No usa innerHTML: todo el texto del modelo entra como nodo de texto.
 * Accesible: resumen en aria-label, formas distintas por serie (no solo color)
 * y la misma información como tabla.
 * 1.2: anotaciones, banda de incertidumbre y, si se pasan `onPick`, `isSel` e `isDim`, elementos que se pueden elegir.
 * Quien lo envuelve (viz/InlineViz.jsx) pone la barra, el teclado y la selección enlazada; aquí solo se dibuja.
 */
import { For, Show, createMemo } from 'solid-js'
import { t } from '../stores/i18n.js'
import { vt } from '../viz/vizText.js'
import '../styles/viz.css'
import { layoutXY, layoutPie, fmt, chartSummary } from '../services/chartspec.js'

const MARCAS = ['circle', 'square', 'diamond', 'triangle', 'cross', 'ring']

function Marca(props) {
  const { x, y, k, s = 4 } = props
  const c = `ch-fill ch-s${props.i % 6}`
  switch (MARCAS[props.i % MARCAS.length]) {
    case 'square':   return <rect class={c} x={x - s} y={y - s} width={s * 2} height={s * 2} />
    case 'diamond':  return <path class={c} d={`M${x},${y - s - 1} L${x + s + 1},${y} L${x},${y + s + 1} L${x - s - 1},${y} Z`} />
    case 'triangle': return <path class={c} d={`M${x},${y - s - 1} L${x + s + 1},${y + s} L${x - s - 1},${y + s} Z`} />
    case 'cross':    return <path class={`ch-stroke ch-s${props.i % 6}`} d={`M${x - s},${y - s} L${x + s},${y + s} M${x - s},${y + s} L${x + s},${y - s}`} />
    case 'ring':     return <circle class={`ch-ring ch-s${props.i % 6}`} cx={x} cy={y} r={s} />
    default:         return <circle class={c} cx={x} cy={y} r={s} data-k={k} />
  }
}

export default function ChartBlock(props) {
  const spec = () => props.spec
  const cls = (p) => (props.onPick ? ` ch-pick${props.isSel?.(p) ? ' ch-sel' : ''}${props.isDim?.(p) ? ' ch-dim' : ''}` : '')
  const pick = (p) => (props.onPick ? { onClick: () => props.onPick(p) } : {})
  const mono = () => (props.mono ? ' ch-mono' : '')
  const xy = createMemo(() => spec().type === 'pie' ? null : layoutXY(spec(), 640, 300))
  const pie = createMemo(() => spec().type === 'pie' ? layoutPie(spec(), 100) : null)
  const unit = () => spec().unit || ''
  const filas = () => {
    const s = spec()
    if (s.type === 'scatter') return s.series.flatMap(se => se.points.map(p => [se.name, fmt(p.x), fmt(p.y) + unit()]))
    if (s.type === 'pie') return s.labels.map((l, i) => [l, fmt(s.series[0].values[i]) + unit()])
    return s.labels.map((l, i) => [l, ...s.series.map(se => fmt(se.values[i]) + unit())])
  }
  const cabecera = () => {
    const s = spec()
    if (s.type === 'scatter') return [t('chart.series'), 'x', 'y']
    if (s.type === 'pie') return [t('chart.item'), t('chart.value')]
    return [t('chart.item'), ...s.series.map(se => se.name)]
  }
  const leyenda = () => spec().type === 'pie'
    ? spec().labels.map((l, i) => ({ name: `${l} · ${fmt(layoutPie(spec())[i].pct)}%`, i }))
    : (spec().series.length > 1 || spec().type === 'scatter') ? spec().series.map((s, i) => ({ name: s.name, i })) : []

  return (
    <figure class={`chart-block${mono()}`} role="group" aria-label={chartSummary(spec())}>
      <Show when={spec().title}><figcaption class="chart-title">{spec().title}</figcaption></Show>

      <Show when={xy()}>
        {(L) => (
          <svg class="chart-svg" viewBox={`0 0 ${L().W} ${L().H}`} role="img" aria-hidden="true" focusable="false">
            <For each={L().yTicks}>
              {(tk) => (
                <g>
                  <line class="ch-grid" x1={L().plot.x} x2={L().plot.x + L().plot.w} y1={tk.y} y2={tk.y} />
                  <text class="ch-label" x={L().plot.x - 6} y={tk.y + 3} text-anchor="end">{fmt(tk.v)}</text>
                </g>
              )}
            </For>
            <line class="ch-axis" x1={L().plot.x} x2={L().plot.x + L().plot.w} y1={L().zeroY} y2={L().zeroY} />
            <For each={L().xTicks}>
              {(tk, i) => (
                <Show when={spec().type === 'scatter' || spec().labels.length <= 12 || i() % Math.ceil(spec().labels.length / 12) === 0}>
                  <text class="ch-label" x={tk.x} y={L().plot.y + L().plot.h + 16} text-anchor="middle">{tk.label ?? fmt(tk.v)}</text>
                </Show>
              )}
            </For>
            <Show when={spec().xLabel}><text class="ch-label ch-axis-title" x={L().plot.x + L().plot.w / 2} y={L().H - 4} text-anchor="middle">{spec().xLabel}{spec().xUnit ? ` (${spec().xUnit})` : ''}</text></Show>
            <Show when={spec().yLabel}><text class="ch-label ch-axis-title" x={10} y={L().plot.y + 4}>{spec().yLabel}</text></Show>

            <For each={L().notes.filter(n => n.kind === 'range')}>
              {(n) => <g><rect class="ch-range" x={n.x1} y={L().plot.y} width={Math.max(2, n.x2 - n.x1)} height={L().plot.h} /><text class="ch-label ch-note" x={(n.x1 + n.x2) / 2} y={L().plot.y + L().plot.h - 6} text-anchor="middle">{n.text}</text></g>}
            </For>
            <Show when={L().band}><path class={`ch-fill ch-band ch-s${L().band.series % 6}`} d={L().band.d} /></Show>

            <Show when={spec().type === 'bar'}>
              <For each={L().series}>
                {(s, si) => (
                  <For each={s.bars}>
                    {(b) => <rect class={`ch-fill ch-s${si() % 6}${cls({ series: s.name, label: b.label, value: b.v })}`} {...pick({ series: s.name, label: b.label, value: b.v })} x={b.x} y={b.y} width={b.w} height={Math.max(b.h, 0.5)} rx="2"><title>{`${s.name} · ${b.label}: ${fmt(b.v)}${unit()}`}</title></rect>}
                  </For>
                )}
              </For>
            </Show>

            <Show when={spec().type === 'line'}>
              <For each={L().series}>
                {(s, si) => (
                  <g>
                    <path class={`ch-line ch-s${si() % 6}`} d={s.d} />
                    <For each={s.pts.length > 80 ? [] : s.pts}>{(p) => <g class={cls({ series: s.name, label: p.label, value: p.v })} {...pick({ series: s.name, label: p.label, value: p.v })}><circle class="ch-hit" cx={p.x} cy={p.y} r="11" /><Marca x={p.x} y={p.y} i={si()} s={3.5} /><title>{`${s.name} · ${p.label}: ${fmt(p.v)}${unit()}`}</title></g>}</For>
                  </g>
                )}
              </For>
            </Show>

            <Show when={spec().type === 'scatter'}>
              <For each={L().series}>
                {(s, si) => <For each={s.pts}>{(p) => <g class={cls({ series: s.name, x: p.vx, y: p.vy })} {...pick({ series: s.name, x: p.vx, y: p.vy })}><circle class="ch-hit" cx={p.x} cy={p.y} r="9" /><Marca x={p.x} y={p.y} i={si()} s={3.5} /><title>{`${s.name}: (${fmt(p.vx)}, ${fmt(p.vy)})`}</title></g>}</For>}
              </For>
            </Show>

            <For each={L().notes.filter(n => n.kind !== 'range')}>
              {(n, i) => (
                <Show when={n.x !== undefined} fallback={
                  <g><line class={`ch-ref${n.kind === 'target' ? ' ch-target' : ''}`} x1={L().plot.x} x2={L().plot.x + L().plot.w} y1={n.y} y2={n.y} /><text class="ch-label ch-note" x={L().plot.x + L().plot.w} y={n.y - 4} text-anchor="end">{n.text}</text></g>}>
                  <g>
                    <line class={`ch-ref${n.kind === 'anomaly' ? ' ch-anomaly' : ''}`} x1={n.x} x2={n.x} y1={L().plot.y + 4 + (i() % 3) * 13} y2={L().plot.y + L().plot.h} />
                    <text class="ch-label ch-note" x={n.x > L().W * 0.7 ? n.x - 5 : n.x + 5} y={L().plot.y + 10 + (i() % 3) * 13} text-anchor={n.x > L().W * 0.7 ? 'end' : 'start'}>{(n.kind === 'anomaly' ? '! ' : '') + n.text}</text>
                  </g>
                </Show>
              )}
            </For>
          </svg>
        )}
      </Show>

      <Show when={pie()}>
        {(P) => (
          <svg class="chart-svg chart-pie" viewBox="-120 -112 240 224" role="img" aria-hidden="true" focusable="false">
            <For each={P()}>
              {(s, i) => (
                <g>
                  <path class={`ch-fill ch-slice ch-s${i() % 6}${cls({ series: spec().series[0].name, label: s.label, value: s.v })}`} {...pick({ series: spec().series[0].name, label: s.label, value: s.v })} d={s.d}><title>{`${s.label}: ${fmt(s.v)}${unit()} (${fmt(s.pct)}%)`}</title></path>
                  <Show when={s.pct >= 7}><text class="ch-label ch-onslice" x={s.lx} y={s.ly + 3} text-anchor="middle">{fmt(s.pct)}%</text></Show>
                </g>
              )}
            </For>
          </svg>
        )}
      </Show>

      <Show when={spec().band}><p class="chart-band-note">{vt('viz.band_' + spec().band.kind, { series: spec().series[spec().band.series].name })}</p></Show>
      <Show when={leyenda().length}>
        <ul class="chart-legend">
          <For each={leyenda()}>
            {(l) => (
              <li>
                <svg width="14" height="14" viewBox="-7 -7 14 14" aria-hidden="true">
                  <Show when={spec().type === 'pie'} fallback={<Marca x={0} y={0} i={l.i} s={4} />}>
                    <rect class={`ch-fill ch-s${l.i % 6}`} x="-6" y="-6" width="12" height="12" rx="2" />
                  </Show>
                </svg>
                <span>{l.name}</span>
              </li>
            )}
          </For>
        </ul>
      </Show>

      <details class="chart-table">
        <summary>{t('chart.table')}</summary><div class="disclosure-grid"><div>
        <table>
          <thead><tr><For each={cabecera()}>{(h) => <th>{h}</th>}</For></tr></thead>
          <tbody><For each={filas()}>{(r) => <tr><For each={r}>{(c) => <td>{c}</td>}</For></tr>}</For></tbody>
        </table>
      </div></div></details>
    </figure>
  )
}
