import { render } from 'solid-js/web'
import { createSignal, createEffect, For, Show, onMount } from 'solid-js'
import { t } from '../stores/i18n.js'
import { activeConvId, chatState } from '../stores/chat.js'
import { openPreview } from '../stores/preview.js'
import { toast } from './Toaster.jsx'

const base='/api/files/checkpoints'
let reviewing=false
async function get(url) {
  const r=await fetch(url)
  if(!r.ok)throw Error()
  return r.json()
}
export async function review(conv,point) {
  if(reviewing)return
  if(!conv||activeConvId()!==conv||chatState.isStreaming)return toast.info(t('pal.nothing_to_undo'))
  reviewing=true
  try {
    const cp=point??(await get(base+'?conv='+encodeURIComponent(conv))).checkpoints.find(c=>c.files)?.id
    if(!cp)return toast.info(t('pal.nothing_to_undo'))
    const data=await get(base+'/'+cp+'/manifest?conv='+encodeURIComponent(conv))
    if(activeConvId()!==conv||chatState.isStreaming)return
    await new Promise(resolve=>{
      const host=document.createElement('div')
      document.body.append(host)
      const dispose=render(()=><Review manifest={data} conv={conv} done={next=>{
        dispose()
        host.remove()
        resolve()
        if(next)queueMicrotask(()=>review(conv,next))
      }}/>,host)
    })
  } catch {toast.error(t('side.undo_error'))}
  finally {reviewing=false}
}

function Review(props) {
  let dialog
  const m=props.manifest
  const files=[...new Set(m.changes.map(c=>c.path))]
  const [picked,setPicked]=createSignal(files)
  const [busy,setBusy]=createSignal(false)
  const [result,setResult]=createSignal(null)
  const [conflicts,setConflicts]=createSignal([])
  const [diff,setDiff]=createSignal(null)
  const [error,setError]=createSignal('')
  let next
  onMount(()=>dialog.showModal())
  createEffect(()=>{if(activeConvId()!==props.conv||chatState.isStreaming)dialog.close()})
  async function apply() {
    if(busy()||result()||activeConvId()!==props.conv||chatState.isStreaming||!picked().length)return
    setBusy(true)
    setError('')
    try {
      const r=await fetch(base+'/'+m.id+'/confirm',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({conv:props.conv,manifest:m,paths:picked()})})
      const data=await r.json()
      if(r.status===409){setDiff(data.diff);setConflicts(data.conflicts);setError(t('side.undo_conflict'));return}
      if(!r.ok)throw Error()
      setResult(data)
      toast.success(t('side.undone'))
    } catch {setError(t('side.undo_error'))}
    finally {setBusy(false)}
  }
  return <dialog ref={dialog} class="and-dialog restore14" aria-labelledby="restore14-heading"
    onCancel={e=>{if(busy())e.preventDefault()}} onClose={()=>props.done(next)}>
    <h3 id="restore14-heading">{result()?t('side.undone'):t('sess.restore')} · #{m.id}</h3>
    <p>{new Date(m.created*1000).toLocaleString()}</p>
    <Show when={!result()} fallback={<For each={[...new Set(result()?.restored||[])]}>{path=>
      <Show when={m.changes.find(row=>row.path===path)?.op!=='create'} fallback={<p>{path} · {t('common.delete')}</p>}>
      <button class="btn btn-glass" onClick={()=>{dialog.close();openPreview(path)}}>{path}</button></Show>}</For>}>
      <p>{t('ui14.scope')}</p>
      <For each={files}>{path=><label classList={{conflict:conflicts().includes(path)}}>
        <input type="checkbox" disabled={busy()} checked={picked().includes(path)} onChange={e=>{
          setPicked(e.currentTarget.checked?[...picked(),path]:picked().filter(x=>x!==path))
          setError('')
        }}/>
        <span>{m.changes.filter(c=>c.path===path&&c.src).map(c=>c.src+' → ')}{path}</span>
      </label>}</For>
    </Show>
    <Show when={error()}><p role="alert">{error()}</p></Show>
    <Show when={diff()}><details><summary>{t('ag.card_diff')}</summary><div class="disclosure-grid"><div><For each={Object.entries(diff())}>{pair=>
      <section><strong>{pair[0]}</strong><pre>{pair[1]}</pre></section>}</For></div></div></details></Show>
    <footer>
      <button class="btn btn-glass" disabled={busy()} onClick={()=>dialog.close()}>{t(result()?'common.close':'common.cancel')}</button>
      <Show when={!result()}><button class="btn btn-primary" disabled={busy()||!picked().length} onClick={apply}>{t('sess.restore')}</button></Show>
      <Show when={result()?.undo_cp}><button class="btn btn-primary" onClick={()=>{next=result().undo_cp;dialog.close()}}>{t('ui14.redo')}</button></Show>
    </footer>
  </dialog>
}
