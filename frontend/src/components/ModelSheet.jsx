import {createSignal,createMemo,For,Show,onMount,onCleanup} from 'solid-js'
import {Portal} from 'solid-js/web'
import axios from 'axios'
import {t} from '../stores/i18n.js'
import { familyOf } from '../services/work17.js'

const name=m=>m.name||m.id
export default function ModelSheet(p){
  const [visible,setVisible]=createSignal(false)
  return <>
    <button class="u4-model" onClick={()=>setVisible(true)}>{name(p.item)} ↗</button>
    <Show when={visible()}><Portal><Detail {...p} close={()=>setVisible(false)}/></Portal></Show>
  </>
}
function Detail(p){
  let dialog
  const [all,setAll]=createSignal(p.items||[])
  const [cur,setCur]=createSignal(p.item)
  const [error,setError]=createSignal(false)
  const [history,setHistory]=createSignal([])
  const ctl=new AbortController()
  const records=createMemo(()=>all().filter(m=>familyOf(m)===familyOf(cur())&&name(m)!==name(cur())))
  const info=createMemo(()=>{
    const m=cur()
    return [[t('ctx.title'),m.context??m.ctx],['GB',m.vram_estimated_gb??m.gb],['B',m.params_b],['Params',m.params],['Dim',m.dim],['tok/s',m.est_tokens_per_sec],['T',m.tier],['SPDX',m.license]].filter(([,v])=>v!=null&&v!=='')
  })
  onMount(async()=>{
    dialog.showModal()
    try {
      const r=await axios.get('/api/models/'+(p.embedding?'embeddings':'catalog'),{signal:ctl.signal})
      const list=r.data.models||[]
      setAll(list)
      setCur(m=>list.find(x=>name(x)===name(m))||m)
    } catch { if(!ctl.signal.aborted)setError(true) }
  })
  onCleanup(()=>ctl.abort())
  function choose(m,back=false){
    setHistory(h=>back?h.slice(0,-1):[...h.slice(-19),cur()])
    setCur(m);dialog.scrollTop=0
  }
  return <dialog ref={dialog} class="u4-detail" onClose={p.close} aria-labelledby="u4-model-name">
    <header><button class="ui-btn sm" onClick={()=>history().length?choose(history().at(-1),true):p.close()}>← {t('imp.back')}</button>
      <button class="ui-btn sm" onClick={p.close}>{t('uic.close')}</button></header>
    <small>{p.embedding?'Embedding':'LLM'} · {cur().family||familyOf(cur())}</small>
    <h2 id="u4-model-name">{name(cur())}</h2><p>{cur().description||cur().note}</p>
    <div class="u4-facts"><For each={info()}>{pair=><div><b>{String(pair[1])}</b><small>{pair[0]}</small></div>}</For></div>
    <Show when={cur().uses?.length}><p>{cur().uses.join(' · ')}</p></Show>
    <h3>{t('u4.family')}</h3>
    <For each={records()} fallback={<small>{error()?t('err.retry'):t('desk.empty')}</small>}>{m=>
      <button class="u4-relative" onClick={()=>choose(m)}><b>{name(m)}</b><span>{m.params_b?m.params_b+'B':m.dim||''} →</span></button>}</For>
  </dialog>
}
