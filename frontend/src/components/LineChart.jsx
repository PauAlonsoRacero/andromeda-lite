/**
 * LineChart.jsx — gráfico de líneas en SVG para las series del anillo de muestras.
 * Escala fija (0–100 %) o automática para tasas; cuadrícula, leyenda con texto y trazos distintos (no solo color),
 * y lectura exacta al pasar el puntero o enfocar con el teclado. Sin animación: respeta prefers-reduced-motion por construcción.
 */
import { createSignal, For, Show } from 'solid-js'
import { RING_MAX } from '../services/sysstream.js'
import { t } from '../stores/i18n.js'

const W = 300, DASH = ['', '5 3', '1.5 3']

export function pathOf(data, max, h) {
  const n = data.length, step = W / (RING_MAX - 1), x0 = W - (n - 1) * step
  let d = '', pen = false
  data.forEach((v, i) => {
    if (v == null) { pen = false; return }
    const y = h - Math.min(1, Math.max(0, v / max)) * h
    d += `${pen ? 'L' : 'M'}${(x0 + i * step).toFixed(1)} ${y.toFixed(1)} `
    pen = true
  })
  return d.trim()
}

/** Área bajo la serie (para el relleno en degradado del Estado del sistema): misma línea cerrada contra el eje. */
export function areaOf(data, max, h) {
  const n = data.length, step = W / (RING_MAX - 1), x0 = W - (n - 1) * step
  const pts = data.map((v, i) => (v == null ? null : [x0 + i * step, h - Math.min(1, Math.max(0, v / max)) * h])).filter(Boolean)
  if (pts.length < 2) return ''
  return `M${pts[0][0].toFixed(1)} ${h} ` + pts.map(([x, y]) => `L${x.toFixed(1)} ${y.toFixed(1)}`).join(' ') + ` L${pts.at(-1)[0].toFixed(1)} ${h} Z`
}

export default function LineChart(props) {
  const h = () => props.height || 84
  const max = () => props.max || 100
  const fmt = (v) => (v == null ? '—' : props.fmt ? props.fmt(v) : `${Math.round(v)} %`)
  const [hover, setHover] = createSignal(null)
  const len = () => Math.max(0, ...props.series.map((s) => s.data.length))
  function at(e) {
    const r = e.currentTarget.getBoundingClientRect()
    const i = Math.round(((e.clientX - r.left) / r.width) * (RING_MAX - 1))
    setHover(Math.min(len() - 1, Math.max(0, i - (RING_MAX - len()))))
  }
  const idx = () => (hover() == null ? len() - 1 : hover())
  const lastText = () => props.series.map((s) => `${s.name}: ${fmt(s.data[idx()])}`).join(' · ')

  return (
    <figure class="sm-chart" aria-label={props.label}>
      <svg viewBox={`0 0 ${W} ${h()}`} preserveAspectRatio="none" role="img" aria-label={`${props.label}. ${lastText()}`} tabindex="0"
        onPointerMove={at} onPointerLeave={() => setHover(null)} onFocus={() => setHover(null)}
        onKeyDown={(e) => { if (e.key === 'ArrowLeft') setHover(Math.max(0, idx() - 1)); if (e.key === 'ArrowRight') setHover(Math.min(len() - 1, idx() + 1)) }}>
        <For each={[0, 0.5, 1]}>{(f) => <line class="sm-grid" x1="0" x2={W} y1={h() - f * h()} y2={h() - f * h()} />}</For>
        <Show when={props.series[0]}><path class="sm-area" d={areaOf(props.series[0].data, max(), h())} fill={props.series[0].color} stroke="none" /></Show>
        <For each={props.series}>
          {(s, i) => <path class="sm-line" d={pathOf(s.data, max(), h())} stroke={s.color} stroke-dasharray={DASH[i() % 3]} fill="none" vector-effect="non-scaling-stroke" />}
        </For>
        <Show when={hover() != null && len() > 0}>
          <line class="sm-cursor" y1="0" y2={h()} x1={W - (len() - 1 - hover()) * (W / (RING_MAX - 1))} x2={W - (len() - 1 - hover()) * (W / (RING_MAX - 1))} vector-effect="non-scaling-stroke" />
        </Show>
      </svg>
      <span class="sm-axis sm-axis-top">{fmt(max())}</span>
      <span class="sm-axis sm-axis-bot">0</span>
      <figcaption class="sm-legend" aria-live="off">
        <For each={props.series}>
          {(s, i) => (
            <span class="sm-key">
              <svg width="18" height="8" aria-hidden="true"><line x1="0" x2="18" y1="4" y2="4" stroke={s.color} stroke-width="2" stroke-dasharray={DASH[i() % 3]} /></svg>
              {s.name} <b>{fmt(s.data[idx()])}</b>
            </span>
          )}
        </For>
        <Show when={hover() != null}><span class="sm-when">{t('sm.ago').replace('{s}', String(Math.max(0, len() - 1 - hover())))}</span></Show>
      </figcaption>
    </figure>
  )
}
