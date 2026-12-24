import { ask } from '../services/dialog.js'
import {createSignal, For, Show} from 'solid-js'
import axios from 'axios'
import { t, lang } from '../stores/i18n.js'

export default function ProjectSchedule(p) {
  const [active,start]=createSignal(false)
  const [kind,setKind]=createSignal('daily')
  const [busy,wait]=createSignal(false)
  const [message,setMessage]=createSignal('')
  const [models,setModels]=createSignal([])
  const [mode,setMode]=createSignal('none')
  function open(){
    start(true)
    setMessage('')
    setMode('none')
    axios.get('/api/models/ollama').then(r=>setModels((r.data.models||[]).map(x=>x.name||x).filter(x=>!/embed|bge|nomic|minilm|e5-|rerank/i.test(x)))).catch(()=>setModels([]))
  }
  const timezone=Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
  async function create(e) {
    e.preventDefault()
    if(busy())return
    const values=new FormData(e.currentTarget)
    const days=values.getAll('days').map(Number)
    const pid=p.pid
    const title=values.get('title').trim()
    const prompt=values.get('prompt').trim()
    if(!title||!prompt||(kind()==='weekly'&&!days.length)){setMessage(t('sch.days'));return}
    const task={title,prompt,kind:kind(),at:values.get('at'),tz:values.get('tz'),days,project_id:pid,require_team:values.has('team'),tools:mode()==='none'?'none':'act',model:values.get('model')||null}
    wait(true)
    try{
      const grant=mode()==='skip'
      if(grant&&!await ask(title+' · '+t('pj17.warn')))return
      const {data}=await axios.post('/api/schedules',task)
      if(grant){
        try{await axios.post('/api/schedules/'+data.id+'/grant',{minutes:60})}
        catch{start(false);setMessage(t('pj17.check'));return}
      }
      if(pid===p.pid){start(false);setMessage(t('canvas.saved')+' · '+title)}
    }catch{setMessage(t('p5.error'))}
    finally{wait(false)}
  }
  return <div class="pj16-schedule">
    <Show when={message()}><p role="status">{message()}</p></Show>
    <Show when={active()} fallback={<button class="mac-btn" onClick={open}>{t('sch.new')}</button>}>
      <form onSubmit={create}>
        <label>{t('sch.name')}<input class="g-input" name="title" value={p.name} required/></label>
        <label>{t('sch.prompt')}<textarea class="g-input" name="prompt" required/></label>
        <div class="pj-btns"><For each={['daily','weekly','monthly']}>{k=>
          <button type="button" class="mac-btn" aria-pressed={kind()===k} onClick={()=>setKind(k)}>{t('sch.kind_'+k)}</button>}</For></div>
        <Show when={kind()==='weekly'}><div class="pj-btns"><For each={[0,1,2,3,4,5,6]}>{day=>
          <label><input type="checkbox" name="days" value={day}/>{new Date(2026,0,5+day).toLocaleDateString(lang(),{weekday:'short'})}</label>}</For></div></Show>
        <Show when={kind()==='monthly'}><label>{t('sch.days')}<input type="number" class="g-input" name="days" min="1" max="31" value="1" required/></label></Show>
        <label>{t('sch.at')}<input type="time" class="g-input" name="at" value="09:00" required/></label>
        <label>{t('pj16.tz')}<input class="g-input" name="tz" value={timezone} required/></label>
        <label>{t('pal.g_model')}<select name="model" class="g-input">
          <option value="">Auto</option>
          <Show when={p.model}><option selected value={p.model}>{p.model}</option></Show>
          <For each={models().filter(m=>m!==p.model)}>{m=><option value={m}>{m}</option>}</For>
        </select></label>
        <label>{t('sch.tools')}<select class="g-input" onChange={e=>setMode(e.currentTarget.value)}>
          <option value="none">Auto · {t('sch.tools_none')}</option>
          <option value="manual">{t('pj17.manual')}</option>
          <option value="skip">{t('pj17.skip')}</option>
        </select></label>
        <Show when={mode()!=='none'}><p>{t('sch.tools_hint')}</p></Show>
        <label><input type="checkbox" name="team"/>{t('pj17.team')}</label><p>{t('sch.note')}</p>
        <button type="button" class="mac-btn" disabled={busy()} onClick={()=>start(false)}>{t('sch.cancel')}</button>
        <button class="mac-btn primary" disabled={busy()}>{t(busy()?'sch.running':'sch.create')}</button>
      </form>
    </Show>
  </div>
}
