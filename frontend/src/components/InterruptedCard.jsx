/**
 * InterruptedCard.jsx — «Esta tarea se interrumpió»: Reanudar / Descartar (Fase 1.4).
 * Las ejecuciones sin estado final salen del registro de eventos. Reanudar NO repite nada por sí mismo: envía un mensaje que le
 * dice al modelo qué quedó hecho y qué no, y las herramientas peligrosas pendientes se marcan como «no repetir».
 */
import { For, Show, createEffect, createSignal, on } from 'solid-js'
import axios from 'axios'
import { activeConvId, setSendRequest, chatState } from '../stores/chat.js'
import { t } from '../stores/i18n.js'

export default function InterruptedCard() {
  const [runs, setRuns] = createSignal([])
  const sid = () => activeConvId() || 'agent'
  async function load() {
    try { setRuns((await axios.get(`/api/session/${encodeURIComponent(sid())}/interrupted`)).data.runs || []) } catch { setRuns([]) }
  }
  // al abrir/cambiar de conversación, nunca mientras se genera una respuesta
  createEffect(on(() => [sid(), chatState.isStreaming], () => { if (!chatState.isStreaming) load() }))
  async function resume(r) {
    try {
      const j = (await axios.post(`/api/session/${encodeURIComponent(sid())}/runs/${r.run_id}/resume`)).data
      setRuns(runs().filter(x => x.run_id !== r.run_id))
      setSendRequest(j.message)
    } catch { load() }
  }
  async function discard(r) {
    try { await axios.post(`/api/session/${encodeURIComponent(sid())}/runs/${r.run_id}/discard`) } catch { /* ya no estaba */ }
    setRuns(runs().filter(x => x.run_id !== r.run_id))
  }
  return (
    <For each={runs().slice(0, 1)}>{(r) => (
      <div class="sheet-note ag-interrupted" role="status" style="margin-bottom:8px">
        <div>⏸ {t('ag.interrupted')} {r.completed.length ? `· ${t('ag.interrupted_done')}: ${r.completed.length}` : ''}</div>
        <Show when={r.blocked.length}><div style="font-size:var(--fs-xs);color:var(--text-3)">{t('ag.interrupted_unsafe')}: {r.blocked.map(c => c.name).join(', ')}</div></Show>
        <div class="sheet-actions" style="margin-top:6px">
          <button class="btn btn-glass" onClick={() => discard(r)}>{t('ag.discard')}</button>
          <button class="btn btn-primary" onClick={() => resume(r)}>{t('ag.resume')}</button>
        </div>
      </div>
    )}</For>
  )
}
