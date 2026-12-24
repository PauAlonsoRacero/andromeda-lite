/**
 * TimeChart.jsx — Gráficos de tiempo de Analíticas: barras de actividad y líneas.
 * Un solo eje, trazo fino, valor al pasar el ratón o con las flechas del teclado. El SVG se mide, no se estira: el texto y el trazo
 * conservan su tamaño a cualquier ancho. Los colores salen del tema.
 */
import { For, Show, createMemo, createSignal, onCleanup, onMount } from 'solid-js'
import { niceMax, nearestIndex, tickIndexes, timeLabel } from '../../widgets/timechart.js'
import { t, lang } from '../../stores/i18n.js'

const AXIS = 18                                                    // alto reservado para las fechas

function useWidth() {
  const [w, setW] = createSignal(0)
  let el
  onMount(() => {
    const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width)))
    ro.observe(el)
    onCleanup(() => ro.disconnect())
  })
  return [w, e => { el = e }]
}

function Tip(props) {
  return (
    <div class="tc-tip" style={{ left: `${Math.min(Math.max(props.x, 60), Math.max(60, props.width - 60))}px` }} aria-hidden="true">
      <span class="tc-when">{props.when}</span>
      <For each={props.rows}>{r => <span class="tc-row"><i class={r.cls} />{r.label && <em>{r.label}</em>}<b>{r.value}</b></span>}</For>
    </div>
  )
}

/** Flechas, Inicio y Fin recorren los puntos; Escape o perder el foco quita la marca. */
function keyMove(e, n, at, set) {
  const next = { ArrowLeft: Math.max(0, (at ?? n) - 1), ArrowRight: Math.min(n - 1, (at ?? -1) + 1), Home: 0, End: n - 1, Escape: null }[e.key]
  if (next === undefined) return
  e.preventDefault()
  set(next)
}

/** Una barra por hora o día. `points` trae una fila por barra; `field` es el dato que se dibuja (null = sin datos, no es un cero).
 *  Con `errors` la parte fallida va encima, en rojo. */
export function PeriodBars(props) {
  const [width, ref] = useWidth()
  const [at, setAt] = createSignal(null)
  const H = 208
  const pts = () => props.points || []
  const val = p => p[props.field] ?? 0
  const bad = p => (props.errors ? p.errors : 0)
  const max = createMemo(() => props.max || niceMax(Math.max(...pts().map(val), 0)))
  const gutter = () => 12 + Math.max(...[1, .5].map(f => props.format(max() * f).length)) * 6      // sitio para los valores del eje
  const plot = () => Math.max(0, width() - gutter())
  const step = () => plot() / Math.max(1, pts().length)
  const bar = () => Math.min(40, Math.max(2, step() * (step() > 14 ? .62 : .8)))
  const y = v => (v / max()) * (H - 10)
  const cur = () => (at() == null ? null : pts()[at()])
  const rows = () => [{ cls: 'tc-c1', label: props.name, value: cur()[props.field] == null ? '—' : props.format(val(cur())) },
    ...(bad(cur()) ? [{ cls: 'tc-bad', label: t('an.failed'), value: bad(cur()) }] : [])]
  return (
    <div class="tc" ref={ref} tabindex="0" role="img" aria-label={props.label}
      onKeyDown={e => keyMove(e, pts().length, at(), setAt)} onBlur={() => setAt(null)}
      onPointerMove={e => setAt(nearestIndex(e.clientX - e.currentTarget.getBoundingClientRect().left - step() / 2, pts().map((_, i) => i * step())))}
      onPointerLeave={() => setAt(null)}>
      <svg width={width()} height={H + AXIS + 4} aria-hidden="true">
        <For each={[1, .5]}>{f => <>
          <line class="tc-grid" x1="0" x2={plot()} y1={H - y(max() * f)} y2={H - y(max() * f)} />
          <text class="tc-lab" x={width()} y={H - y(max() * f) + 4} text-anchor="end">{props.format(max() * f)}</text>
        </>}</For>
        <line class="tc-base" x1="0" x2={plot()} y1={H} y2={H} />
        <For each={pts()}>{(p, i) => {
          const x = () => i() * step() + (step() - bar()) / 2
          const good = () => y(val(p) - bad(p)), gap = () => (bad(p) && val(p) > bad(p) ? 2 : 0)
          return (
            <g classList={{ 'tc-dim': at() != null && at() !== i() }}>
              <Show when={val(p) > bad(p)}><path class="tc-f1" d={top(x(), H, bar(), Math.max(1, good()), bad(p) ? 0 : 4)} /></Show>
              <Show when={bad(p)}><path class="tc-fbad" d={top(x(), H - good() - gap(), bar(), Math.max(2, y(bad(p)) - gap()), 4)} /></Show>
            </g>
          )
        }}</For>
        <For each={tickIndexes(pts().length, plot())}>{i => (
          <text class="tc-lab" x={i * step() + step() / 2} y={H + 18} text-anchor={i === 0 && step() < 40 ? 'start' : 'middle'}
            dx={i === 0 && step() < 40 ? -step() / 2 : 0}>{timeLabel(pts()[i].t, props.bucket, lang())}</text>
        )}</For>
      </svg>
      <Show when={cur()}><Tip x={at() * step() + step() / 2} width={width()} when={timeLabel(cur().t, props.bucket, lang(), true)} rows={rows()} /></Show>
    </div>
  )
}

/** Barra apoyada en la base con el extremo redondeado. */
function top(x, base, w, h, r) {
  const k = Math.min(r, h, w / 2)
  return `M${x},${base}V${base - h + k}Q${x},${base - h} ${x + k},${base - h}H${x + w - k}Q${x + w},${base - h} ${x + w},${base - h + k}V${base}Z`
}

/** Líneas en el tiempo. `series` = [{label, points:[{t, v}]}], como mucho dos; un hueco de datos no se rellena con ceros. */
export function TimeLines(props) {
  const [width, ref] = useWidth()
  const [at, setAt] = createSignal(null)
  const H = () => props.height || 120
  const times = createMemo(() => [...new Set(props.series.flatMap(s => s.points.map(p => p.t)))].sort((a, b) => a - b))
  const max = createMemo(() => niceMax(Math.max(...props.series.flatMap(s => s.points.map(p => p.v)), 0)))
  const x = ts => {
    const a = times()[0], b = times()[times().length - 1]
    return b === a ? width() / 2 : 5 + ((ts - a) / (b - a)) * (width() - 10)
  }
  const y = v => H() - (v / max()) * (H() - 10)
  const path = s => s.points.map((p, i) => `${i ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join('')
  const cur = () => (at() == null ? null : times()[at()])
  const hourly = () => times()[times().length - 1] - times()[0] < 2 * 86400
  const when = (ts, full) => timeLabel(ts, hourly() ? 'hour' : 'day', lang(), full)
  const cls = i => (props.series.length > 1 && i === 0 ? 'tc-c2' : 'tc-c1')
  const hits = () => props.series.map((s, i) => ({ s, i, p: s.points.find(p => p.t === cur()) })).filter(h => h.p)
  return (
    <div class="tc" ref={ref} tabindex="0" role="img" aria-label={props.label}
      onKeyDown={e => keyMove(e, times().length, at(), setAt)} onBlur={() => setAt(null)}
      onPointerMove={e => setAt(nearestIndex(e.clientX - e.currentTarget.getBoundingClientRect().left, times().map(x)))}
      onPointerLeave={() => setAt(null)}>
      <svg width={width()} height={H() + AXIS} aria-hidden="true">
        <line class="tc-grid" x1="0" x2={width()} y1="10" y2="10" /><line class="tc-base" x1="0" x2={width()} y1={H()} y2={H()} />
        <For each={props.series}>{(s, i) => <>
          <path class={`tc-line ${cls(i())}`} d={path(s)} />
          <Show when={s.points.length < 3}><For each={s.points}>{p => <circle class={`tc-dot ${cls(i())}`} cx={x(p.t)} cy={y(p.v)} r="4" />}</For></Show>
        </>}</For>
        <Show when={cur() != null}>
          <line class="tc-cross" x1={x(cur())} x2={x(cur())} y1="10" y2={H()} />
          <For each={hits()}>{h => <circle class={`tc-dot ${cls(h.i)}`} cx={x(h.p.t)} cy={y(h.p.v)} r="4" />}</For>
        </Show>
        <text class="tc-lab" x={width()} y="6" text-anchor="end">{props.format(max())}</text>
        <text class="tc-lab" x="0" y={H() + 14}>{when(times()[0])}</text>
        <Show when={times().length > 1}><text class="tc-lab" x={width()} y={H() + 14} text-anchor="end">{when(times()[times().length - 1])}</text></Show>
      </svg>
      <Show when={cur() != null}><Tip x={x(cur())} width={width()} when={when(cur(), true)}
        rows={hits().map(h => ({ cls: cls(h.i), label: props.series.length > 1 ? h.s.label : '', value: props.format(h.p.v) }))} /></Show>
      <Show when={props.series.length > 1}>
        <div class="tc-legend"><For each={props.series}>{(s, i) => <span><i class={cls(i())} />{s.label}</span>}</For></div>
      </Show>
    </div>
  )
}
