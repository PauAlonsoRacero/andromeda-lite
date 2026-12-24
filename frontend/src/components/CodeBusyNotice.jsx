/**
 * CodeBusyNotice.jsx — ACC-03 (D5): «Carpeta en uso por <tarea>». Solo una tarea escribe en cada carpeta; la que llega después
 * puede esperar a que se libere (y entonces se envía sola) o trabajar en un worktree nuevo (otra carpeta, otra reserva).
 * Nunca cambia de carpeta sin que la persona lo pida: el botón del worktree es explícito.
 */
import { Show, createSignal, onCleanup } from 'solid-js'
import axios from 'axios'
import { setCodeCfg } from '../stores/agent.js'
import { tp } from '../services/pmnText.js'
import { busyText, waitFree, stopHolder, openWorktree } from '../services/folderBusy.js'
import Icon from './Icon.jsx'

export default function CodeBusyNotice(props) {
  // props: busy (parseBusy), onRetry(), onClose(), onFolders?()
  const [state, setState] = createSignal('')       // '' | 'waiting' | 'worktree' | 'error'
  let stop = false
  onCleanup(() => { stop = true })
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
  const wait = async () => {
    setState('waiting')
    const ok = await waitFree(props.busy.folder, { get: (u) => axios.get(u).then((r) => r.data), sleep, cancelled: () => stop })
    if (stop) return
    if (ok) props.onRetry?.(); else setState('error')                // onRetry ya cierra el aviso; cerrarlo antes perdía el mensaje
  }
  const stopIt = async () => {
    setState('stopping')
    try {
      const ok = await stopHolder(props.busy, { post: (u) => axios.post(u), get: (u) => axios.get(u).then((r) => r.data), sleep })
      if (ok) props.onRetry?.(); else setState('error')
    } catch { setState('error') }
  }
  const worktree = async () => {
    setState('worktree')
    try {
      const id = await openWorktree(props.busy.folder, (u, b) => axios.post(u, b).then((r) => r.data))
      await props.onFolders?.()
      setCodeCfg({ folderId: id })
      props.onRetry?.()
    } catch { setState('error') }
  }
  return (
    <div class="env-empty warn code-busy" role="alert" data-testid="folder-busy">
      <Icon name="warning" size={18} />
      <b>{busyText(props.busy, tp)}</b>
      <span class="env-sub">{tp('pmn.fb_one_writer')}</span>
      <div class="env-acts">
        <Show when={state() !== 'waiting'} fallback={<span class="env-sub" role="status">{tp('pmn.fb_waiting')}</span>}>
          <button class="btn btn-glass" data-testid="folder-busy-wait" disabled={state() === 'worktree'} onClick={wait}>{tp('pmn.fb_wait')}</button>
        </Show>
        <Show when={props.busy.holder.sameApp && props.busy.holder.jobId}>
          <button class="btn btn-primary" data-testid="folder-busy-stop" disabled={['stopping', 'worktree'].includes(state())} onClick={stopIt}>{tp('pmn.fb_stop')}</button>
        </Show>
        <Show when={props.busy.canWorktree}>
          <button class="btn btn-glass" data-testid="folder-busy-worktree" disabled={state() === 'worktree'} onClick={worktree}>
            <Icon name="folder" size={13} />{tp('pmn.fb_worktree')}</button>
        </Show>
        <button class="btn btn-ghost" onClick={() => { stop = true; props.onClose?.() }}>{tp('pmn.fb_dismiss')}</button>
      </div>
      <Show when={state() === 'error'}><div class="env-err" role="alert">{tp('pmn.fb_error')}</div></Show>
    </div>
  )
}
