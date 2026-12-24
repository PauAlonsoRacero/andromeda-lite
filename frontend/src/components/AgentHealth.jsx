/**
 * AgentHealth.jsx — salud del agente (Fase 17.1): éxito por herramienta, motivos de parada, rondas, compactaciones, llamadas mal formadas.
 * Todo sale del registro de eventos local (solo metadatos); no hay red ni dependencias nuevas. El incógnito no se guarda, así que no aparece.
 */
import { createSignal, onMount, Show, For } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'

const pct = (x) => (x == null ? '—' : `${Math.round(x * 100)}%`)

export default function AgentHealth() {
  const [d, setD] = createSignal(null)
  const [err, setErr] = createSignal(false)
  async function cargar() {
    try { setD((await axios.get('/api/session/health/summary')).data); setErr(false) } catch { setErr(true) }
  }
  onMount(cargar)
  return (
    <div class="ah-card">
      <div class="ah-head">
        <span class="ah-title">{t('health.title')}</span>
        <button class="btn btn-glass btn-xs" onClick={cargar} aria-label={t('health.refresh')}>↻</button>
      </div>
      <Show when={!err()} fallback={<div class="sm-note bad">{t('health.error')}</div>}>
        <Show when={d()?.runs} fallback={<div class="sm-note">{t('health.empty')}</div>}>
          <div class="ah-kpis">
            <div><b>{d().runs}</b><span>{t('health.runs')}</span></div>
            <div><b>{d().rounds_p50 ?? '—'}</b><span>{t('health.rounds')} (p50)</span></div>
            <div><b>{d().rounds_p95 ?? '—'}</b><span>{t('health.rounds')} (p95)</span></div>
            <Show when={d().ttft_samples}><div><b>{d().ttft_p50_ms != null ? Math.round(d().ttft_p50_ms) + ' ms' : '—'}</b><span>{t('health.ttft')} (p50)</span></div></Show>
            <div><b>{d().compactions_per_run ?? '—'}</b><span>{t('health.compactions')}</span></div>
            <div><b>{pct(d().malformed_rate)}</b><span>{t('health.malformed')}</span></div>
          </div>
          <Show when={d().tools.length}>
            <div class="ah-sub">{t('health.tools')}</div>
            <For each={d().tools.slice(0, 8)}>{(x) => (
              <div class="ah-row">
                <span class="ah-name">{x.name}</span>
                <span class="ah-bar"><i style={`width:${Math.round((x.success_rate ?? 0) * 100)}%`} classList={{ bad: (x.success_rate ?? 1) < 0.7 }} /></span>
                <span class="ah-num">{pct(x.success_rate)} · {x.calls}{x.ms_p95 != null ? ` · p95 ${Math.round(x.ms_p95)} ms` : ''}</span>
              </div>
            )}</For>
          </Show>
          <Show when={Object.keys(d().stops).length}>
            <div class="ah-sub">{t('health.stops')}</div>
            <div class="ah-chips"><For each={Object.entries(d().stops)}>{([k, n]) => <span class="ah-chip">{k} · {n}</span>}</For></div>
          </Show>
          <Show when={Object.keys(d().prefix_breaks || {}).length}>
            <div class="ah-sub">{t('health.prefix')} · ~{d().prefix_break_recomputed_tokens} tok</div>
            <div class="ah-chips"><For each={Object.entries(d().prefix_breaks)}>{([k, n]) => <span class="ah-chip">{k} · {n}</span>}</For></div>
          </Show>
        </Show>
      </Show>
    </div>
  )
}
