/**
 * InferenceHealth.jsx — «Salud de la inferencia»: qué modelos hay cargados, cuánto va en GPU y avisos (contexto casi lleno,
 * solo CPU…). Datos: /api/inference/health. Vive en Sistema.
 */
import { createSignal, For, Show, onMount, onCleanup } from 'solid-js'
import { t } from '../stores/i18n.js'
import { pollWhileVisible } from '../services/poll.js'
import ModelStatus from './ModelStatus.jsx'

export default function InferenceHealth() {
  const [health, setHealth] = createSignal(null)
  async function load() {
    try { const r = await fetch('/api/inference/health'); setHealth(r.ok ? await r.json() : null) } catch { setHealth(null) }
  }
  onMount(() => { load(); const stop = pollWhileVisible(load, 8000); onCleanup(stop) })
  return (
    <div class="sheet-card" aria-live="polite">
      <ModelStatus />
      <Show when={health()?.reachable} fallback={<div class="sheet-note">{t('sto.health_unreachable')}</div>}>
        <Show when={health().models.length} fallback={<div class="sheet-note">{t('sto.health_none')}</div>}>
          <For each={health().models}>{(m) => (
            <>
              <div class="sheet-kv"><span>{m.model}</span><b>{m.gpu_pct == null ? '' : `${m.gpu_pct} % GPU`}</b></div>
              <For each={m.warnings}>{(w) => <div class="sheet-note">{w.severity === 'info' ? 'ℹ' : '⚠'} {Object.entries(w.params || {}).reduce((s, [k, v]) => s.replace(`{${k}}`, v), t(`health.${w.code}`))}</div>}</For>
            </>
          )}</For>
        </Show>
      </Show>
    </div>
  )
}
