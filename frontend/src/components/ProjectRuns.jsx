/**
 * ProjectRuns.jsx — vista «Proyecto» del panel Progreso (maestro 1.2 §11.6). SOLO LECTURA.
 * Una fila por chat del proyecto, calculada en el servidor de los eventos de cada chat por separado.
 * Solo se muestra con ≥ 2 chats en el proyecto. El panel del chat sigue mostrando únicamente ese chat.
 */
import { createSignal, createEffect, onCleanup, For, Show } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { activeProject, loadConversation } from '../stores/chat.js'
import { sidePanelOpen } from '../stores/sidepanel.js'

const GROUPS = ['needs_approval', 'running', 'queued', 'error', 'done', 'idle']

export default function ProjectRuns() {
  const [data, setData] = createSignal(null)
  let timer
  const load = async () => {
    const p = activeProject()
    if (!p?.id) { setData(null); return }
    try { setData((await axios.get(`/api/projects/${encodeURIComponent(p.id)}/runs`)).data) } catch { setData(null) }
  }
  createEffect(() => {
    clearInterval(timer)
    if (sidePanelOpen() && activeProject()?.id) { load(); timer = setInterval(load, 5000) }
  })
  onCleanup(() => clearInterval(timer))
  const by = (g) => (data()?.runs || []).filter(r => r.status === g)
  return (
    <Show when={data()?.available}>
      <h3 class="sp-h">{t('side.project_view')}</h3>
      <p class="sp-empty">{t('side.project_note')}</p>
      <For each={GROUPS}>{(g) => (
        <Show when={by(g).length}>
          <div class="sp-pg" role="group" aria-label={t(`side.pg_${g}`)}>
            <div class="sp-pg-h">{t(`side.pg_${g}`)}</div>
            <For each={by(g)}>{(r) => (
              <button class={`sp-file sp-run ${r.status}`} onClick={() => loadConversation(r.conversation_id)} title={r.current_step_title || r.title}>
                <span class={`sp-dot-run ${r.status}`} aria-hidden="true" />
                <span class="sp-file-txt"><b>{r.title || t('chat.new_conversation')}</b>
                  <Show when={r.current_step_title}><span class="sp-run-step"> · {r.current_step_title}</span></Show></span>
                <Show when={r.step_total > 0}><span class="sp-badge">{r.steps_done}/{r.step_total}</span></Show>
                <Show when={r.outputs_count > 0}><span class="sp-badge">{r.outputs_count}</span></Show>
              </button>
            )}</For>
          </div>
        </Show>
      )}</For>
    </Show>
  )
}
