import { stackNotices, dismissGesture, announceNotice } from '../services/notice.js'
import { createSignal, Show, For, onCleanup, onMount } from 'solid-js'
import { t } from '../stores/i18n.js'

const [items, update] = createSignal([])
let seq = 0
function push(kind, text, action) {
  if (!text) return
  const item = { id: ++seq, kind, text, action }
  update(list => stackNotices(list, item))
  announceNotice(item)
  return item.id
}
function dismiss(id) { update(list => list.filter(x => x.id !== id)) }
export const toast = {
  success: (text, action) => push('success', text, action),
  info: (text, action) => push('info', text, action),
  error: (text, action) => push('error', text, action),
  async promise(task, labels) {
    const id = push('info', labels.loading)
    try { const result = await task; toast.success(labels.success); return result }
    catch (error) { toast.error(labels.error); throw error }
    finally { dismiss(id) }
  }
}

function Notice({ item }) {
  let timer, start, el, drag
  function begin(e) {
    if (!e.isPrimary || e.button !== 0 || e.target.closest('button')) return
    pause()
    drag = { x:e.clientX, y:e.clientY, t:e.timeStamp }
    el.setPointerCapture?.(e.pointerId)
  }
  function finish(e) {
    if (!drag) return
    const dx = Math.abs(e.clientX-drag.x), dy = Math.abs(e.clientY-drag.y)
    const swipe = dismissGesture(dx, dy, e.timeStamp-drag.t)
    drag = null
    if (e.type === 'pointerup' && swipe) dismiss(item.id)
    else resume()
  }
  let remaining = 4000
  function pause() {
    if (!timer) return
    clearTimeout(timer)
    timer = null
    remaining -= performance.now() - start
  }
  function resume() {
    if (timer || drag || !el?.isConnected || document.hidden || el.matches(':hover,:focus-within')) return
    start = performance.now()
    timer = setTimeout(() => dismiss(item.id), Math.max(remaining, 300))
  }
  const visibility = () => document.hidden ? pause() : resume()
  onMount(() => { resume(); document.addEventListener('visibilitychange', visibility) })
  onCleanup(() => { pause(); document.removeEventListener('visibilitychange', visibility) })
  return <div ref={el} class="notice13" data-kind={item.kind} role="group"
    onPointerDown={begin} onPointerUp={finish} onPointerCancel={finish} onPointerEnter={pause} onPointerLeave={resume} onFocusIn={pause} onFocusOut={()=>queueMicrotask(resume)}>
    <span>{item.text}</span>
    <Show when={item.action?.label && typeof item.action?.run === 'function'}>
      <button type="button" class="notice-action" onClick={()=>{dismiss(item.id);item.action.run()}}>{item.action.label}</button>
    </Show>
    <button type="button" aria-label={t('common.close')} onClick={()=>dismiss(item.id)}>×</button>
  </div>
}
export default function Toaster() {
  return <div class="notices13"><For each={items()}>{item=><Notice item={item}/>}</For></div>
}
