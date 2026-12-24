/**
 * QualityPanel.jsx — Calidad percibida (👍/👎) con intervalo de Wilson (MLOps fase 4).
 * Con menos votos de los necesarios NO muestra una nota: dice cuántos faltan.
 */
import { For, Show, createResource } from 'solid-js'
import axios from 'axios'
import { ciBar, qualityState, missing, formatCi } from '../widgets/quality.js'
import { metricsRange } from '../stores/settings.js'
import { t } from '../stores/i18n.js'

const COLOR = { ok: 'var(--green)', warn: 'var(--amber)', bad: 'var(--red)', none: 'var(--text-3)' }
const MARK = { ok: '●', warn: '▲', bad: '■', none: '○' }

function Row(props) {
  const s = props.s, bar = () => ciBar(s.rate, s.ci), st = () => qualityState(s)
  return (
    <tr>
      <th scope="row" class="q-name">{props.name}</th>
      <td class="q-n">{s.n}</td>
      <td class="q-bar">
        <Show when={bar()} fallback="—">
          <span class="q-axis" aria-hidden="true">
            <span class="q-ci" style={{ left: bar().left + '%', width: bar().width + '%', background: COLOR[st()] }} />
            <span class="q-pt" style={{ left: bar().point + '%' }} />
          </span>
        </Show>
      </td>
      <td class="q-v" style={`color:${COLOR[st()]}`}>{MARK[st()]} {formatCi(s)}</td>
    </tr>
  )
}

export default function QualityPanel() {
  const [data] = createResource(() => metricsRange(), async (range) => {
    try { return (await axios.get('/api/metrics/quality', { params: { range } })).data } catch { return null }
  })
  const o = () => data()?.overall
  return (
    <section class="mx-card mx-l" aria-label={t('mx.q.title')}>
      <header class="mx-head"><h3 class="mx-title">{t('mx.q.title')}</h3></header>
      <Show when={data()} fallback={<div class="mx-empty">{data.loading ? '' : t('mx.error')}</div>}>
        <Show when={o().n > 0} fallback={<div class="mx-empty">{t('mx.q.none')}</div>}>
          <Show when={!o().enough}>
            <p class="q-warn" role="status">{t('mx.q.few').replace('{n}', String(o().n)).replace('{missing}', String(missing(o(), data().min_labels)))}</p>
          </Show>
          <table class="q-table">
            <thead><tr><th scope="col">{t('mx.q.who')}</th><th scope="col">{t('mx.q.votes')}</th><th scope="col"><span class="sr-only">{t('mx.q.ci')}</span></th><th scope="col">{t('mx.q.rate')}</th></tr></thead>
            <tbody>
              <Row name={t('mx.q.all')} s={o()} />
              <For each={data().models}>{(m) => <Row name={m.model} s={m} />}</For>
            </tbody>
          </table>
          <p class="mx-note" style="margin:8px 0 0">{t('mx.q.note')}{data().limit_note ? ' ' + t('mx.q.limit') : ''}</p>
        </Show>
      </Show>
    </section>
  )
}
