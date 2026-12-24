/**
 * StatusLine.jsx — CC-17: línea de estado (modelo · modo · contexto · velocidad…). Segmentos integrados elegidos en `statusline.json`
 * (GET /api/cc/statusline); no ejecuta guiones. Lee props reactivas: cambiar de modelo o de modo se refleja al instante.
 * props: model, mode, context (último evento de contexto), tokPerSec, startedAt
 */
import { For, Show, createSignal, onMount } from 'solid-js'
import axios from 'axios'
import { tp } from '../services/pmnText.js'
import { buildSegments, pickOrder, DEFAULT_SEGMENTS } from '../services/statusline.js'

export default function StatusLine(props) {
  const [cfg, setCfg] = createSignal({ segments: DEFAULT_SEGMENTS, separator: ' · ' })
  onMount(async () => { try { setCfg((await axios.get('/api/cc/statusline')).data) } catch { /* sin servidor: segmentos por defecto */ } })
  const segs = () => buildSegments({ model: props.model, mode: props.mode, context: props.context, tokPerSec: props.tokPerSec, startedAt: props.startedAt }, pickOrder(cfg()))
  return (
    <Show when={segs().length}>
      <div class="status-line stl-line" role="status" aria-label={tp('pmn.cc4_statusline')} data-testid="status-line">
        <For each={segs()}>{(s, i) => <><Show when={i() > 0}><span aria-hidden="true">{cfg().separator || ' · '}</span></Show><span data-seg={s.id}>{s.text}</span></>}</For>
      </div>
    </Show>
  )
}
