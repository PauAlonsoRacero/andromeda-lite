/**
 * ThreadView.jsx — Un hilo de Andromeda Code abierto: su conversación, los agentes trabajando en vivo, sus archivos fijados y su
 * «Revisión» (solo lo que cambió este hilo). Todo se pide por el id del hilo: al cambiar de hilo no queda nada del anterior.
 */
import { For, Show, Suspense, createSignal, createResource, createEffect, lazy, on, onCleanup, untrack } from 'solid-js'
import axios from 'axios'
import Icon from './Icon.jsx'
import ItemMenu from './ItemMenu.jsx'
import AgentSteps from './AgentSteps.jsx'
import FileCards from './FileCards.jsx'
import { tp as t } from '../services/pmnText.js'
import { approvalBody } from '../services/approvalcard.js'
import { emptyRun, applyEvents } from '../services/agentRun.js'
import { flowKey, parseChecklist, speaker, decisionState, pollMs, errKey, stableMessages, REMINDER_DAYS } from '../services/threads.js'
import { refreshThreads as refetchList, reviewWanted, setReviewWanted } from '../stores/codeThreads.js'
const ThreadReview = lazy(() => import('./ThreadReview.jsx'))
const ThreadFiles = lazy(() => import('./ThreadFiles.jsx'))

export default function ThreadView(props) {
  const [data, { refetch, mutate }] = createResource(() => props.id, async (id, { value }) => {
    const d = (await axios.get(`/api/code/threads/${id}`)).data
    return { ...d, messages: stableMessages(value?.messages, d.messages) }
  })
  const [run, setRun] = createSignal(emptyRun())
  const [text, setText] = createSignal('')
  const [msg, setMsg] = createSignal('')
  const [renaming, setRenaming] = createSignal(false)
  const [menu, setMenu] = createSignal(null)              // sus opciones, fijas mientras está abierto (el hilo se sondea)
  const [doomed, setDoomed] = createSignal(null)          // borrar: null | 'ask' | 'unsaved' (hay cambios sin llevar a la carpeta)
  const [reviewOpen, setReviewOpen] = createSignal(untrack(reviewWanted) === props.id)
  setReviewWanted(null)
  let menuAnchor
  const [busy, setBusy] = createSignal(false)
  let timer = null, disposed = false
  const th = () => data()?.thread
  const tick = async () => {
    await refetch()
    const j = data()?.job
    if (j?.id) {
      try {
        const r = await axios.get(`/api/agent/jobs/${encodeURIComponent(j.id)}`, { params: { after: untrack(run).jobId === j.id ? untrack(run).next : 0 } })
        const base = untrack(run).jobId === j.id ? untrack(run) : { ...emptyRun(), jobId: j.id }
        setRun({ ...applyEvents(base, r.data.events || [], r.data.next), jobId: j.id, status: r.data.status })
      } catch { /* el siguiente sondeo lo reintenta */ }
    } else if (untrack(run).jobId) setRun(emptyRun())
  }
  createEffect(() => {
    clearTimeout(timer)
    const loop = async () => {
      try { if (!document.hidden) await tick() } catch { setMsg(t('thr.e_generic')) }
      if (!disposed) timer = setTimeout(loop, pollMs(th()))
    }
    timer = setTimeout(loop, pollMs(untrack(th)))
  })
  onCleanup(() => { disposed = true; clearTimeout(timer) })
  createEffect(() => { if (props.id) axios.post(`/api/code/threads/${props.id}/seen`).catch(() => {}) })

  async function act(path, body = {}) {
    setBusy(true); setMsg('')
    try {
      const r = await axios.post(`/api/code/threads/${props.id}/${path}`, body)
      if (r.data.thread) mutate({ ...data(), thread: r.data.thread })
      await tick()
      refetchList()
      return true
    } catch (e) { setMsg(t(errKey(e?.response?.data))); return false } finally { setBusy(false) }
  }
  async function approve(a, choice, note) {
    try { await axios.post(`/api/agent/jobs/${encodeURIComponent(run().jobId)}/approve`, approvalBody(a.id, choice, note)) } catch { setMsg(t('thr.e_generic')) }
    await tick()
  }
  async function remove(confirm = false) {
    const r = await axios.delete(`/api/code/threads/${props.id}`, { data: { confirm }, validateStatus: () => true })
    if (r.status === 200) return props.onBack()
    setDoomed(r.data?.code === 'unsaved' ? 'unsaved' : null)
    if (r.data?.code !== 'unsaved') setMsg(t(errKey(r.data)))
  }
  const busyNow = () => ['working', 'queued', 'blocked'].includes(th()?.state)
  const menuItems = () => [
    { id: 'rename', label: t('thr.rename'), icon: 'rename' },
    { id: 'resolve', label: t(th()?.resolved ? 'thr.reopen' : 'thr.resolve'), icon: 'archive', disabled: !!th()?.job_id, testId: 'thr-resolve' },
    { id: 'remind', label: t('thr.remind'), sub: [...REMINDER_DAYS.map(d => ({ id: String(d), label: t('thr.days').replace('{n}', d) })), ...(th()?.reminder_at ? [{ id: '0', label: t('thr.remind_off') }] : [])] },
    { sep: true },
    { id: 'delete', label: t('thr.delete'), icon: 'trash', danger: true, disabled: !!th()?.job_id, testId: 'thr-delete' }]
  function pick(id, sub) {
    setMenu(null)
    if (id === 'rename') setRenaming(true)
    else if (id === 'resolve') act('resolve', { resolved: !th()?.resolved })
    else if (id === 'remind' && sub) act('reminder', { days: +sub })
    else if (id === 'delete') setDoomed('ask')
  }
  const steps = () => parseChecklist(th()?.checklist)
  // Lo creado en el turno en marcha; al terminar ya viene en el mensaje del hilo y no se repite
  const liveFiles = () => (data()?.messages || []).some(m => m.data?.job && m.data.job === run().jobId) ? [] : run().outputs || []

  return (
    <div class="thr-view" data-testid="thread-view">
      <div class="thr-head">
        <button class="ui-icon-btn sm" onClick={props.onBack} aria-label={t('thr.back')} title={t('thr.back')}><Icon name="chevron" size={14} /></button>
        <Show when={!renaming()} fallback={
          <input class="thr-rename" value={th()?.title || ''} aria-label={t('thr.rename')} autofocus
            onKeyDown={async (e) => { if (e.key === 'Enter') { if (await act('rename', { title: e.currentTarget.value })) setRenaming(false) } else if (e.key === 'Escape') setRenaming(false) }} />}>
          <b class="thr-title" onDblClick={() => setRenaming(true)}>{th()?.title}</b>
        </Show>
        <Show when={th()}><span class="thr-chip" data-testid="thr-flow" data-flow={th().flow} data-state={th().state}>{t(flowKey(th()))}</span></Show>
        <Show when={busyNow()}><button class="ui-icon-btn sm" disabled={busy()} onClick={() => act('stop')} data-testid="thr-stop" title={t('thr.stop')} aria-label={t('thr.stop')}><Icon name="stop" size={14} /></button></Show>
        <button class="ui-icon-btn sm" ref={menuAnchor} aria-haspopup="menu" aria-expanded={!!menu()} onClick={() => setMenu(menu() ? null : menuItems())} data-testid="thr-menu" title={t('thr.actions')} aria-label={t('thr.actions')}><Icon name="more" size={14} /></button>
        <Show when={menu()}><ItemMenu kind="thread" anchor={menuAnchor} label={t('thr.actions')} items={menu()} onClose={() => setMenu(null)} onPick={pick} /></Show>
      </div>
      <Show when={doomed()}>
        <div class="thr-confirm" role="alertdialog" aria-label={t('thr.delete')} data-testid="thr-delete-confirm">
          <p>{t(doomed() === 'unsaved' ? 'thr.delete_unsaved' : 'thr.delete_ask')}</p>
          <div class="thr-row"><button class="ui-btn sm" onClick={() => setDoomed(null)}>{t('thr.cancel')}</button>
            <button class="ui-btn sm danger" data-testid="thr-delete-go" onClick={() => remove(doomed() === 'unsaved')}>{t('thr.delete')}</button></div>
        </div>
      </Show>
      <Suspense><ThreadReview thread={th()} tick={`${th()?.turns}:${th()?.state}:${th()?.work_folder}`} open={reviewOpen()} onOpen={setReviewOpen} onSend={(m) => act('message', { text: m })} onChanged={() => { tick(); refetchList() }} /></Suspense>
      <Suspense><ThreadFiles thread={th()} /></Suspense>
      <Show when={steps().steps.length}>
        <div class="thr-steps" aria-label={t('thr.steps')}>
          <Show when={steps().title}><div class="thr-steps-h">{steps().title}</div></Show>
          <ol><For each={steps().steps}>{(s) => <li data-state={s.state}>{s.text}</li>}</For></ol>
        </div>
      </Show>
      <ol class="thr-msgs" aria-live="polite">
        <For each={data()?.messages || []}>{(m) => {
          const who = speaker(m)
          return (
            <li class={`thr-m who-${who}`}>
              <span class="thr-who" classList={{ 'sr-only': who === 'you' || who === 'agent' }}>{t('thr.who_' + who)}<Show when={who === 'relay'}> · <i>{t('thr.relay_note')}</i></Show></span>
              <Show when={m.data?.team?.length}><AgentSteps steps={[]} approvals={[]} running={false} team={m.data.team} /></Show>
              <Show when={who === 'decision'} fallback={<><Show when={m.text}><div class="thr-txt">{m.text}</div></Show>
                <Show when={m.data?.files?.length}><div class="fc-row"><FileCards files={m.data.files} /></div></Show></>}>
                <div class="thr-card" role="group" aria-label={m.text}>
                  <b>{m.data.question}</b>
                  <Show when={m.data.reason}><p class="thr-note">{t('thr.why')} {m.data.reason}</p></Show>
                  <For each={m.data.options || []}>{(o, i) => (
                    <button class="thr-opt" classList={{ rec: i() === m.data.recommended, chosen: m.data.chosen === i() }}
                      disabled={decisionState(m) !== 'open' || busy()} onClick={() => act('decision', { message_id: m.id, choice: i() })}>
                      <b>{o.label}</b><Show when={i() === m.data.recommended}> <i class="thr-chip st-review_ready">{t('thr.recommended')}</i></Show>
                      <Show when={o.consequence}><span>{o.consequence}</span></Show>
                    </button>
                  )}</For>
                  <Show when={decisionState(m) === 'withdrawn'}><p class="thr-note">{t('thr.withdrawn')}</p></Show>
                </div>
              </Show>
            </li>
          )
        }}</For>
      </ol>
      <Show when={liveFiles().length}><div class="fc-row" data-testid="thr-live-files"><FileCards files={liveFiles()} /></div></Show>
      <Show when={run().jobId}>
        <AgentSteps live running={['running', 'waiting_approval'].includes(run().status)} media={{ folderId: th()?.work_folder || th()?.folder_id }} steps={run().steps} approvals={run().approvals}
          warnings={run().warnings} activity={run().activity} phase={run().phase} plan={run().plan} team={run().team} startedAt={run().startedAt} writing={false} onDecide={approve} />
      </Show>
      <Show when={msg()}><p class="thr-err" role="alert">{msg()}</p></Show>
      <div class="thr-compose">
        <textarea rows="2" value={text()} placeholder={t('thr.write_ph')} aria-label={t('thr.write_ph')} onInput={(e) => setText(e.currentTarget.value)}
          onKeyDown={async (e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && text().trim()) { if (await act('message', { text: text() })) setText('') } }} />
        <button class="ui-btn sm primary" disabled={!text().trim() || busy()} onClick={async () => { if (await act('message', { text: text() })) setText('') }} data-testid="thr-send">{t('thr.send')}</button>
      </div>
    </div>
  )
}
