/**
 * ThreadReview.jsx — «Revisión» de un hilo: un desplegable dentro del propio hilo con lo que cambió él y nada más. Si trabaja en su propia
 * carpeta, desde aquí se llevan sus cambios a la tuya o se descartan.
 */
import { Show, createSignal, createResource, createEffect, on } from 'solid-js'
import axios from 'axios'
import { tp } from '../services/pmnText.js'
import { errKey } from '../services/threads.js'
import { errorMessage } from '../services/errors.js'
import { toast } from './Toaster.jsx'
import { Chevron, Fold } from './ActivityCard.jsx'
import ReviewPane from './ReviewPane.jsx'

export default function ThreadReview(props) {
  const [data, { refetch }] = createResource(() => props.thread?.id, async (id) => { try { return (await axios.get(`/api/code/threads/${id}/review`)).data } catch { return null } })
  createEffect(on(() => props.tick, () => refetch(), { defer: true }))
  const [ask, setAsk] = createSignal(null)                 // 'discard' | {cp, conflicts?}
  const [msg, setMsg] = createSignal('')
  const files = () => data()?.files?.length || 0
  const tree = () => (data()?.worktree?.active && !data().worktree.missing ? data().worktree : null)
  const idle = () => !props.thread?.job_id
  const worth = () => files() > 0 || data()?.checks?.length > 0 || data()?.findings?.length > 0 || (tree() && !tree().clean)
  const label = () => [files() ? tp(files() === 1 ? 'thr.review_file' : 'thr.review_files').replace('{n}', files()) : '',
    data()?.open ? tp(data().open === 1 ? 'thr.review_finding' : 'thr.review_findings').replace('{n}', data().open) : ''].filter(Boolean).join(' · ')
  async function tree_(action) {
    setMsg(''); setAsk(null)
    const r = await axios.post(`/api/code/threads/${props.thread.id}/worktree`, { action, confirm: true }, { validateStatus: () => true })
    if (r.status !== 200) { setMsg(r.data?.conflicts?.length ? `${tp('thr.e_conflicts')} ${r.data.conflicts.join(', ')}` : r.data?.outside?.length ? tp('thr.e_outside') : r.data?.error_key === 'err.folder_busy' ? tp('pmn.fb_in_use') : tp(errKey(r.data))); return }
    if (action === 'apply') toast.success(tp('thr.applied').replace('{n}', r.data.applied?.length || 0))
    props.onChanged?.(); refetch()
  }
  // Un clic: vuelve a como estaba antes de ese turno. Solo pregunta si has editado a mano después.
  async function rewind(cp, force = false) {
    setMsg(''); setAsk(null)
    const url = `/api/code/folders/${data().folder}`
    const r = await axios.post(`${url}/rewind/${cp}`, force ? { force: true } : {}, { validateStatus: () => true })
    if (r.status === 409 && r.data?.conflicts?.length) { setAsk({ cp, conflicts: r.data.conflicts }); return }
    if (r.status !== 200) { setMsg(errorMessage({ response: r })); return }
    toast.success(tp('thr.rewound'))
    refetch()
  }
  return (
    <Show when={worth()}>
      <section class="thr-review" data-testid="thread-review">
        <button type="button" class="thr-review-h" aria-expanded={!!props.open} data-testid="thread-review-toggle" onClick={() => props.onOpen(!props.open)}>
          <b>{tp('thr.review')}</b><small>{label()}</small><Chevron open={!!props.open} />
        </button>
        <Fold open={!!props.open}>
          <Show when={tree() && !tree().clean && idle()}>
            <div class="thr-tree" data-testid="thread-tree">
              <p>{tp('thr.tree_note')}</p>
              <div class="thr-row">
                <button class="ui-btn sm primary" data-testid="tree-apply" onClick={() => tree_('apply')}>{tp('thr.tree_apply')}</button>
                <Show when={ask() === 'discard'} fallback={<button class="ui-btn sm" data-testid="tree-discard" onClick={() => setAsk('discard')}>{tp('thr.tree_discard')}</button>}>
                  <button class="ui-btn sm danger" data-testid="tree-discard-go" onClick={() => tree_('discard')}>{tp('thr.tree_discard_sure')}</button>
                </Show>
              </div>
            </div>
          </Show>
          <Show when={ask()?.cp != null}>
            <div class="thr-confirm" role="alertdialog" aria-label={tp('thr.review')} data-testid="thread-rewind-conflict">
              <p>{tp('thr.rewind_conflict').replace('{files}', ask().conflicts.join(', '))}</p>
              <div class="thr-row"><button class="ui-btn sm" onClick={() => setAsk(null)}>{tp('thr.cancel')}</button>
                <button class="ui-btn sm danger" onClick={() => rewind(ask().cp, true)}>{tp('thr.rewind_force')}</button></div>
            </div>
          </Show>
          <Show when={msg()}><p class="thr-err" role="alert">{msg()}</p></Show>
          <Show when={props.open && data()}>
            <ReviewPane folderId={data().folder} conv={data().conv} data={data()} onReload={refetch} onRewind={rewind} onSend={props.onSend} />
          </Show>
        </Fold>
      </section>
    </Show>
  )
}
