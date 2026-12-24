/**
 * ThreadsPane.jsx — Panel «Hilos» de Andromeda Code (como los hilos de Claude Code).
 * Lista: los hilos de la carpeta, primero los que te necesitan (bloqueado, listo para revisar, falló, recordatorio vencido), con su
 * progreso n/m y un punto si hay respuesta sin leer. «Nuevo hilo»: una tarea que trabaja sola en esta carpeta (en cola: un modelo
 * a la vez, y lo que tú hagas delante tiene prioridad).
 * Hilo abierto: lista de pasos, conversación (lo que escriben otros agentes se marca como DATO sin autoridad), tarjetas de
 * decisión con un toque y todo lo demás (ThreadView.jsx). «Tablero»: los mismos hilos por columnas según cómo van (ThreadBoard.jsx).
 */
import { For, Show, Suspense, createSignal, createEffect, createMemo, lazy, on } from 'solid-js'
import axios from 'axios'
import Icon from './Icon.jsx'
import { t as tMain } from '../stores/i18n.js'
import { tp } from '../services/pmnText.js'
import { codeCfg } from '../stores/agent.js'
import { forcedModel } from '../stores/activeModel.js'
import { activeConvId, newConversation, conversations } from '../stores/chat.js'
import { codeJobOptions } from '../widgets/codeMode.js'
import { threadGroups, stateKey, needsYou, createBody, errKey } from '../services/threads.js'
import { paneMax, togglePaneMax } from '../stores/codePane.js'
import ThreadView from './ThreadView.jsx'
import { refreshThreads as refetchList, threadRows as rows, threadError, selectedThread as open, selectThread as setOpen, setReviewWanted, threadBoard as board, setThreadBoard as setBoard, creatingThread as creating, setCreatingThread as setCreating } from '../stores/codeThreads.js'
import '../styles/threads.css'
const ThreadBoard = lazy(() => import('./ThreadBoard.jsx'))
// Textos thr.* / envp.* en el espacio bajo demanda (i18n/pmn): el diccionario principal está en su presupuesto de tamaño
const t = (k) => (/^(thr|envp)\./.test(k) ? tp(k) : tMain(k))

export default function ThreadsPane(props) {
  const folderId = () => codeCfg().folderId
  const [query, search] = createSignal('')
  const [mine, onlyMine] = createSignal(false)
  const [fold, setFold] = createSignal({resolved:true})
  const [posting, setPosting] = createSignal(false)
  const groups = createMemo(() => threadGroups(rows(), query(), mine() ? activeConvId() || '-' : null))
  const [task, setTask] = createSignal('')
  const [title, setTitle] = createSignal('')
  const [apart, setApart] = createSignal(false)            // en su propia carpeta (worktree)
  const [err, setErr] = createSignal('')
  createEffect(on([folderId, activeConvId], () => {
    setTask(''); setTitle(''); setErr(''); setCreating(false); setOpen(null)
  }, { defer:true }))

  async function create() {
    if (posting() || props.incognito?.() || !folderId() || !task().trim()) return
    setPosting(true)
    setErr('')
    const request = { task: task(), title: title() }
    const parentId = activeConvId() || newConversation(null,'code',folderId())
    const body = createBody({ folderId: folderId(), ...request,
      parent: parentId, isolation: apart() ? 'worktree' : 'none', opts: codeJobOptions({ ...codeCfg(), on: true }) })
    let model = forcedModel()
    if (!model) {                                   // automático: el primer modelo de conversación instalado (como el chat)
      try {
        const d = (await axios.get('/api/models/ollama')).data
        model = (d.models || []).map(m => m?.name ?? m).find(n => !/embed|bge|nomic|minilm|e5-|rerank/i.test(String(n))) || ''
      } catch { model = '' }
    }
    try {
      if (folderId() !== body.folder_id || parentId !== activeConvId() || props.incognito?.()) return
      const r = await axios.post('/api/code/threads', { ...body, model })
      await refetchList()
      if (folderId() !== body.folder_id || parentId !== activeConvId() || props.incognito?.()) return
      setTask(''); setTitle(''); setCreating(false)
      setOpen(r.data.thread.id)
    } catch (e) { setErr(t(errKey(e?.response?.data))) }
    finally { setPosting(false) }
  }

  return (
    <div class="thr" data-testid="threads-pane">
      <Show when={!props.incognito?.()} fallback={<p class="thr-note">{t('thr.e_incognito')}</p>}>
      <Show when={!open()} fallback={<Show when={open()} keyed>{id => <ThreadView id={id} onBack={() => { setOpen(null); refetchList() }} />}</Show>}>
        <div class="thr-search">
          <input type="search" aria-label={t('thr.search')} placeholder={t('thr.search')} value={query()} onInput={e=>search(e.currentTarget.value)} />
          <button class="ui-btn sm" aria-pressed={mine()} onClick={()=>onlyMine(!mine())}>{t('thr.mine')}</button>
          <button class="ui-icon-btn sm" data-testid="thr-board" aria-pressed={board()} title={t('thr.board')} aria-label={t('thr.board')} onClick={() => { setBoard(!board()); if (board() !== paneMax()) togglePaneMax() }}><Icon name="board" size={16} /></button>
          <button class="ui-btn sm" data-testid="thr-new" onClick={() => { setCreating(v => !v) }} aria-expanded={creating()} title={t('thr.new')} aria-label={t('thr.new')}><Icon name="plus" size={16} /></button>
        </div>
        <Show when={threadError()}><button class="thr-err" onClick={refetchList}>{t('thr.e_generic')} ↻</button></Show>
        <Show when={creating()}>
          <div class="thr-new" role="group" aria-label={t('thr.new')}>
            <textarea rows="4" value={task()} onInput={(e) => setTask(e.currentTarget.value)} placeholder={t('thr.task_ph')} aria-label={t('thr.task_ph')} data-testid="thr-task" />
            <input value={title()} onInput={(e) => setTitle(e.currentTarget.value)} placeholder={t('thr.title_ph')} aria-label={t('thr.title_ph')} />
            <label class="thr-apart"><input type="checkbox" checked={apart()} onChange={(e) => setApart(e.currentTarget.checked)} data-testid="thr-apart" /><span>{t('thr.apart')}<small>{t('thr.apart_note')}</small></span></label>
            <div class="thr-row"><button class="ui-btn sm primary" disabled={!task().trim() || posting()} onClick={create} data-testid="thr-create">{t('thr.create')}</button>
              <button class="ui-btn sm" onClick={() => setCreating(false)}>{t('thr.cancel')}</button></div>
          </div>
        </Show>
        <Show when={err()}><p class="thr-err" role="alert">{err()}</p></Show>
        <Show when={!board()} fallback={<Suspense><ThreadBoard rows={Object.values(groups()).flat()} onOpen={(th, review) => { if (review) setReviewWanted(th.id); if (paneMax()) togglePaneMax(); setBoard(false); setOpen(th.id) }} /></Suspense>}>
        <Show when={Object.values(groups()).some(g => g.length)} fallback={<p class="thr-empty">{t('thr.empty')}</p>}>
          <For each={['waiting','active','finished','resolved']}>{key => <Show when={groups()[key].length}>
          <button class="thr-group" aria-expanded={!fold()[key]} onClick={() => setFold(v=>({...v,[key]:!v[key]}))}>
            {t('thr.'+key)} · {groups()[key].length} <Icon name={fold()[key] ? 'chevron' : 'chevronDown'} size={12} />
          </button>
          <Show when={!fold()[key]}><ul class="thr-list" role="list">
            <For each={groups()[key]}>{(th) => {
              const p = () => th.progress || { done: 0, total: 0 }
              return (
                <li>
                  <button class="thr-item" classList={{ need: needsYou(th), done: th.resolved }} onClick={() => setOpen(th.id)} data-testid={`thr-item-${th.id}`}>
                    <span class="thr-state" data-state={th.state} />
                    <span class="thr-t">{th.title}<Show when={th.unread}><i class="thr-dot" aria-label={t('thr.unread')} /></Show></span>
                    <time>{new Date(th.updated*1000).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'})}</time>
                    <span class="thr-preview">{th.note === 'folder_busy' ? tp('pmn.fb_in_use') : th.preview || th.checklist || t(stateKey(th.state))}</span>
                    <span class={`thr-chip st-${th.state}`}>{t(stateKey(th.state))}</span>
                    <Show when={th.state === 'queued' && th.note === 'folder_busy'}><span class="thr-note" data-testid="thr-folder-busy"> · {tp('pmn.fb_in_use')}</span></Show>
                    <Show when={p().total}><span class="thr-prog">{p().done}/{p().total}</span></Show>
                    <Show when={th.reminder_due}><span class="thr-chip st-blocked">{t('thr.reminder_due')}</span></Show>
                  </button>
                </li>
              )
            }}</For>
          </ul></Show></Show>}</For>
        </Show>
        </Show>
      </Show>
      </Show>
    </div>
  )
}
