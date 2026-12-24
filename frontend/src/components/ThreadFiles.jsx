/** ThreadFiles.jsx — Archivos fijados en un hilo: sus agentes los tienen siempre a mano. Cada hilo guarda los suyos. */
import { For, Show, createSignal, createResource } from 'solid-js'
import axios from 'axios'
import Icon from './Icon.jsx'
import { tp } from '../services/pmnText.js'
import { errKey } from '../services/threads.js'

export default function ThreadFiles(props) {
  const url = () => `/api/code/threads/${props.thread?.id}/files`
  const [paths, { mutate }] = createResource(() => props.thread?.id, async (id) => { try { return (await axios.get(`/api/code/threads/${id}/files`)).data.paths } catch { return [] } })
  const [adding, setAdding] = createSignal(false)
  const [found, setFound] = createSignal([])
  const [err, setErr] = createSignal('')
  let timer
  function look(q) {
    clearTimeout(timer)
    if (!q.trim()) { setFound([]); return }
    timer = setTimeout(async () => {
      try {
        const d = (await axios.get(`/api/code/folders/${props.thread.work_folder || props.thread.folder_id}/fs/search`, { params: { q } })).data
        setFound((d.hits || []).map(h => h.path).filter(p => !(paths() || []).includes(p)).slice(0, 6))
      } catch { setFound([]) }
    }, 160)
  }
  async function save(next) {
    setErr('')
    const r = await axios.put(url(), { paths: next }, { validateStatus: () => true })
    if (r.status !== 200) { setErr(tp(errKey(r.data))); return }
    mutate(r.data.paths); setAdding(false); setFound([])
  }
  return (
    <div class="thr-pins" data-testid="thread-files">
      <For each={paths() || []}>{(p) => (
        <span class="thr-pin" title={p}><Icon name="file" size={12} /><span>{p.split('/').pop()}</span>
          <button type="button" aria-label={`${tp('thr.unpin')}: ${p}`} title={tp('thr.unpin')} onClick={() => save(paths().filter(x => x !== p))}><Icon name="close" size={10} /></button></span>
      )}</For>
      <Show when={adding()} fallback={<button type="button" class="thr-pin add" data-testid="thread-pin-add" onClick={() => setAdding(true)}><Icon name="pin" size={12} />{tp('thr.pin')}</button>}>
        <div class="thr-pin-find">
          <input ref={(el) => queueMicrotask(() => el.focus())} aria-label={tp('thr.pin')} placeholder={tp('thr.pin_ph')} data-testid="thread-pin-input" onInput={(e) => look(e.currentTarget.value)}
            onKeyDown={(e) => { if (e.key === 'Escape') { e.stopPropagation(); setAdding(false); setFound([]) } else if (e.key === 'Enter' && found()[0]) save([...(paths() || []), found()[0]]) }} />
          <Show when={found().length}><ul><For each={found()}>{(p) => <li><button type="button" onClick={() => save([...(paths() || []), p])}>{p}</button></li>}</For></ul></Show>
        </div>
      </Show>
      <Show when={err()}><p class="thr-err" role="alert">{err()}</p></Show>
    </div>
  )
}
