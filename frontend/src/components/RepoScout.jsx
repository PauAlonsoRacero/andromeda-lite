import { For,Show,createSignal,onCleanup } from 'solid-js'
import { t } from '../stores/i18n.js'
import {openExternal} from '../services/openurl.js'
import axios from 'axios'

export default function RepoScout(){
  const [query,setQuery]=createSignal(''),[results,setResults]=createSignal(null)
  const [busy,setBusy]=createSignal(false),[error,setError]=createSignal(false)
  const [picked,setPicked]=createSignal([]),[compare,setCompare]=createSignal(false)
  let request
  onCleanup(()=>request?.abort())
  async function search(e){
    e.preventDefault()
    if(busy()||!query().trim())return
    setBusy(true);setError(false);setCompare(false);setPicked([]);setResults(null)
    request=new AbortController()
    try { setResults((await axios.post('/api/browser/repositories',{q:query().trim()},{signal:request.signal})).data.items) }
    catch { setError(true) }
    finally { setBusy(false) }
  }
  return <details class="u4-scout">
    <summary>Repo Scout · GitHub</summary><div class="disclosure-grid"><div>
    <p>{t('u4.scout')}</p>
    <form onSubmit={search}><input type="search" value={query()} onInput={e=>setQuery(e.currentTarget.value)} maxLength={150} placeholder="GitHub" aria-label="GitHub"/>
      <button class="ui-btn sm" disabled={busy()||!query().trim()}>{busy()?'…':t('u4.search')}</button></form>
    <Show when={error()}><p role="alert">{t('u4.network')}</p></Show>
    <Show when={results()}><button class="ui-btn sm" disabled={picked().length<2} onClick={()=>setCompare(v=>!v)}>{compare()?t('desk.all'):t('u4.compare')} · {picked().length}</button>
      <div class="u4-results"><For each={compare()?picked():results()} fallback={<p>{t('desk.empty')}</p>}>{m=><article>
        <Show when={!compare()}><input type="checkbox" checked={picked().includes(m)} disabled={picked().length===3&&!picked().includes(m)} aria-label={m.name}
          onChange={e=>setPicked(e.currentTarget.checked?[...picked(),m]:picked().filter(x=>x!==m))}/></Show>
        <button class="u4-model" onClick={()=>openExternal('https://github.com/'+m.name)}>{m.name} ↗</button>
        <p>{m.description}</p><small>★ {m.stars} · {m.language} · {m.license} · {m.updated}</small>
      </article>}</For></div>
    </Show>
  </div></div></details>
}
