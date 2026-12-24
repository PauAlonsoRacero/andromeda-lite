import { createSignal, createMemo, For, Show } from 'solid-js'
import { t } from '../../stores/i18n.js'
import { saveTextFile } from '../../services/download.js'
import { reviewRows, reviewFilter, reviewText } from './review.js'
import './review.css'

export default function ReviewPanel(p) {
  const [q,setQ]=createSignal(''), [tag,setTag]=createSignal('')
  const [issues,setIssues]=createSignal(false), [sort,setSort]=createSignal(false)
  const [count,setCount]=createSignal(40), [feedback,setFeedback]=createSignal('')
  const rows=createMemo(()=>reviewRows(p.a))
  const tags=createMemo(()=>[...new Set(rows().map(r=>r.tag))])
  const matches=createMemo(()=>reviewFilter(rows(),{q:q(),tag:tag(),issues:issues(),sort:sort()}))
  const copy=async value=>{
    try { await navigator.clipboard.writeText(value); setFeedback(t('pane.br_copied')) }
    catch {setFeedback(t('err.retry'))}
  }
  async function save(){
    const filename=(p.a.title||p.a.type).replace(/[^\p{L}\p{N}_ -]/gu,'_').slice(0,70)+'-r'+p.a.revision+'.txt'
    const result=await saveTextFile(filename,reviewText(matches()))
    setFeedback(result.ok ? result.path || filename : result.error || t('err.retry'))
  }
  return <aside class="art-review" aria-label={t('desk.inspect')} onKeyDown={e=>{e.stopPropagation();if(e.key==='Escape')p.close()}}>
    <header><b>{t('desk.inspect')}</b><span>{matches().length} / {rows().length}</span>
      <button onClick={p.close} aria-label={t('uic.close')}>×</button></header>
    <input type="search" aria-label={t('desk.filter')} placeholder={t('desk.filter')} value={q()} onInput={e=>{setQ(e.currentTarget.value);setCount(40)}}/>
    <div class="ar-actions">
      <select aria-label={t('desk.filter')} value={tag()} onChange={e=>setTag(e.currentTarget.value)}>
        <option value="">{t('desk.all')}</option>
        <For each={tags()}>{k=><option value={k}>{k}</option>}</For>
      </select>
      <button aria-pressed={issues()} onClick={()=>setIssues(v=>!v)}>{t('desk.issues')} · {rows().filter(r=>r.problem).length}</button>
      <button aria-label={t('desk.order')} aria-pressed={sort()} onClick={()=>setSort(v=>!v)}>A–Z</button>
    </div>
    <small>{t('desk.'+p.a.type)}</small>
    <div class="ar-list">
      <For each={matches().slice(0,count())} fallback={<p>{t('desk.empty')}</p>}>{r=>
        <details><summary><span>{r.problem?'● ':''}{r.tag}</span> {r.title}</summary><div class="disclosure-grid"><div>
          <pre>{r.body||t('desk.empty')}</pre>
          <button disabled={!r.body} onClick={()=>copy(r.body)}>{t('desk.copy')}</button>
        </div></div></details>}</For>
      <Show when={count()<matches().length}><button onClick={()=>setCount(n=>n+40)}>+ {Math.min(40,matches().length-count())}</button></Show>
    </div>
    <small role="status">{feedback()}</small>
    <div class="ar-actions">
      <button disabled={!matches().length} onClick={()=>copy(reviewText(matches()))}>{t('desk.copy')} · {matches().length}</button>
      <button disabled={!matches().length} onClick={save}>{t('desk.export')} .txt</button>
    </div>
  </aside>
}
