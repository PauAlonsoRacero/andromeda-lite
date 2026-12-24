/**
 * TasksPanel.jsx — pestaña «Tareas» de Code (CODE-08): trabajos del agente (con sus subtareas), su estado, el presupuesto de rondas y
 * Cancelar. Todo sale del servidor (/api/agent/jobs): al recargar la página la lista vuelve igual; tras reiniciar el servidor lo que estaba
 * en curso se muestra como «interrumpido».
 */
import { For, Show, Suspense, createSignal, lazy, onCleanup, onMount } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { ct } from '../services/cc2Text.js'   // CC-10: textos de estado/filtro/peek/respuesta
const RoomsPanel = lazy(() => import('./RoomsPanel.jsx'))   // NEW-39: salas de agentes
import { statusKey, budgetLabel, budgetFraction, sortTasks, canCancel, hasActive, measured, consoleIndex } from '../services/tasks.js'

export default function TasksPanel() {
  const [jobs, setJobs] = createSignal([])
  const [err, setErr] = createSignal('')
  const [con, setCon] = createSignal(null)        // NEW-47: consola (tiempo/tokens/coste medidos, aprobaciones con huella, avisos)
  const [q, setQ] = createSignal('')              // CC-10: filtro s:/a:/n:/o:
  const [peek, setPeek] = createSignal({})        // CC-10: id → vista previa (peek)
  const [reply, setReply] = createSignal({})      // CC-10: id → texto de respuesta rápida
  let timer
  async function load() {
    clearTimeout(timer)
    try {
      setJobs(sortTasks((await axios.get('/api/agent/jobs')).data.jobs || []))
      setErr('')
    } catch { setErr(t('tasks.load_failed')) }
    try { setCon((await axios.get('/api/agent/console', { params: q().trim() ? { q: q().trim() } : undefined })).data) } catch { setCon(null) }
    timer = setTimeout(load, hasActive(jobs()) ? 1500 : 5000)
  }
  async function cancel(id) {
    try { await axios.post(`/api/agent/jobs/${id}/cancel`) } catch { /* el siguiente sondeo lo refleja */ }
    load()
  }
  async function decide(j, p, allow) {
    try { await axios.post('/api/agent/console/approve', { job_id: j, id: p.id, allow, fingerprint: p.fingerprint }) } catch { /* 409: la huella cambió; se recarga */ }
    load()
  }
  async function doPeek(id) {
    try { setPeek({ ...peek(), [id]: (await axios.get(`/api/agent/console/${id}/peek`)).data }) } catch { setPeek({ ...peek(), [id]: null }) }
  }
  async function doReply(id) {
    const text = (reply()[id] || '').trim()
    if (!text) return
    try { await axios.post(`/api/agent/console/${id}/reply`, { text }); setReply({ ...reply(), [id]: '' }) } catch { /* 409/400: el trabajo ya no admite respuesta */ }
    load()
  }
  const copyJson = () => navigator.clipboard?.writeText(JSON.stringify(con() || {}, null, 2))
  async function muteAll() {
    try { await axios.put('/api/agent/console/mute', { all: !con()?.muted?.all }) } catch { /* sin cambio */ }
    load()
  }
  const ci = (id) => consoleIndex(con())[id]
  const unk = () => t('tasks.unknown')
  onMount(load)
  onCleanup(() => clearTimeout(timer))
  return (
    <div class="code-tasks" data-testid="tasks-panel">
      <div class="code-cap">{t('tasks.title')}</div>
      <Show when={con()}>
        <div class="tk-row tk-meta" data-testid="console-counts">
          <For each={['needs_approval', 'failed', 'running', 'done']}>{(b) => <span class={`tk-st tk-c-${b}`}>{t('tasks.c_' + b)} {con().counts[b]}</span>}</For>
          <button class="code-undo" onClick={muteAll} aria-pressed={!!con().muted?.all}>{con().muted?.all ? t('tasks.unmute') : t('tasks.mute')}</button>
        </div>
      </Show>
      <div class="tk-row tk-meta" data-testid="console-filter">
        <input class="input" value={q()} placeholder={ct('con.filter')} aria-label={ct('con.filter')} onInput={(e) => setQ(e.currentTarget.value)} onKeyDown={(e) => e.key === 'Enter' && load()} />
        <button class="code-undo" onClick={copyJson}>{ct('con.json')}</button>
      </div>
      <Show when={err()}><div class="code-note" role="alert">{err()}</div></Show>
      <Show when={jobs().length} fallback={<div class="code-none">{t('tasks.none')}</div>}>
        <ul class="tk-list">
          <For each={jobs()}>{(j) => (
            <li class="tk-item" data-testid="task-item" data-status={statusKey(j)}>
              <div class="tk-row">
                <span class={`tk-st tk-${statusKey(j)}`} data-testid="task-status">{t('tasks.st_' + statusKey(j))}</span>
                <Show when={ci(j.id)?.state}><span class="tk-st" data-testid="task-state">{ct('con.s_' + ci(j.id).state)}</span></Show>
                <span class="tk-title" title={j.title}>{j.title || t('tasks.untitled')}</span>
                <button class="code-undo" onClick={() => doPeek(j.id)}>{ct('con.peek')}</button>
              </div>
              <Show when={peek()[j.id]}>
                <div class="tk-row tk-meta" data-testid="task-peek">
                  <span class="tk-title">{peek()[j.id].last_text || '…'}</span>
                  <Show when={peek()[j.id].can_reply}>
                    <input class="input" value={reply()[j.id] || ''} placeholder={ct('con.reply_ph')} onInput={(e) => setReply({ ...reply(), [j.id]: e.currentTarget.value })} />
                    <button class="code-undo" onClick={() => doReply(j.id)}>{ct('con.send')}</button>
                  </Show>
                </div>
              </Show>
              <div class="tk-row tk-meta">
                <span data-testid="task-budget">{t('tasks.rounds')} {budgetLabel(j)}</span>
                <Show when={j.subtasks}><span>{t('tasks.subtasks').replace('{n}', j.subtasks)}</span></Show>
                <Show when={j.pending_approvals}><span class="tk-warn">{t('tasks.waiting')}</span></Show>
                <Show when={canCancel(j)}><button class="code-undo" data-testid="task-cancel" onClick={() => cancel(j.id)}>{t('tasks.cancel')}</button></Show>
              </div>
              <Show when={ci(j.id)}>
                <div class="tk-row tk-meta" data-testid="task-measure">
                  <span>{t('tasks.time')} {measured(ci(j.id).elapsed_s, 's') ?? unk()}</span>
                  <span>{t('tasks.tokens')} {measured(ci(j.id).tokens) ?? unk()}</span>
                  <span>{t('tasks.cost')} {measured(ci(j.id).cost, 'cost') ?? unk()}</span>
                </div>
                <For each={ci(j.id).pending}>{(p) => (
                  <div class="tk-row tk-meta" data-testid="task-approval">
                    <code>{p.tool}</code> <span class="tk-title" title={p.preview}>{p.preview}</span>
                    <button class="code-undo" onClick={() => decide(j.id, p, true)}>{t('tasks.allow_once')}</button>
                    <button class="code-undo" onClick={() => decide(j.id, p, false)}>{t('tasks.deny')}</button>
                  </div>
                )}</For>
              </Show>
              <Show when={budgetFraction(j) !== null && canCancel(j)}>
                <progress class="tk-bar" max="1" value={budgetFraction(j)} aria-label={t('tasks.rounds')} />
              </Show>
              <Show when={j.status === 'interrupted'}><div class="tk-note">{t('tasks.interrupted_note')}</div></Show>
              <Show when={j.error}><div class="tk-note">{j.error}</div></Show>
            </li>
          )}</For>
        </ul>
      </Show>
      <Suspense><RoomsPanel /></Suspense>
    </div>
  )
}
