import { createSignal, createMemo, For, Show } from 'solid-js'
import { filterByKind } from '../services/convKind.js'
import { newest, lastTouch } from '../services/history.js'
import { appMode } from '../stores/appMode.js'
import { folders } from '../stores/codeFolders.js'
import { conversations, loadConversation, deleteConversation, toggleFavorite, newConversation, setSection, inflightIds, turns } from '../stores/chat.js'
import { t, lang } from '../stores/i18n.js'
import { tp } from '../services/pmnText.js'
import './threadLibrary.css'

const fold = text => String(text || '').normalize('NFD').replace(/\p{M}/gu,'').toLowerCase()
export default function ChatsListPanel(props) {
  const [query, setQuery] = createSignal('')
  const [filter, setFilter] = createSignal('all')
  const [editing, edit] = createSignal(null)
  const [limit, setLimit] = createSignal(40)
  const code = () => appMode() === 'code'
  const list = createMemo(() => newest(code() ? filterByKind(conversations(), 'code') : filterByKind(conversations(), 'chat')))
  const sections = createMemo(() => [...new Set(list().map(c => c.section).filter(Boolean))])
  const names = createMemo(() => {
    if (code()) return new Map(folders().map(f => [f.id, f.name]))
    try { return new Map(JSON.parse(localStorage.getItem('andromeda_projects') || '[]').map(p => [p.id, p.name])) }
    catch { return new Map() }
  })
  const place = c => code() ? names().get(c.code?.folderId) || (c.code?.folderId ? t('code.missing') : tp('pmn.lib_unfiled'))
    : [c.section, names().get(c.projectId)].filter(Boolean).join(' · ')
  const live = createMemo(() => new Set(inflightIds()))
  const queued = createMemo(() => new Set(turns().filter(r => r.state === 'queued').map(r => r.id)))
  const filtered = createMemo(() => {
    const q = fold(query().trim())
    return list().filter(c => (filter() === 'all' || (filter() === 'pinned' ? c.favorite : live().has(c.id))) &&
      (!q || fold(c.title + ' ' + place(c)).includes(q)))
  })
  const date = createMemo(() => new Intl.DateTimeFormat(lang(), { day:'numeric', month:'short', year:'numeric' }))
  const open = id => { loadConversation(id); props.onOpen?.() }
  return <div class="panel-page thread-library">
    <div class="panel-page-header">
      <div class="panel-page-title">{code() ? tp('pmn.lib_threads') : t('studio.history')} <small>{filtered().length}</small></div>
      <button class="btn btn-primary" onClick={() => { newConversation(null,appMode()); props.onOpen?.() }}>＋ {code() ? t('nav.new_session') : t('cl.new_conv')}</button>
    </div>
    <div class="lib-tools">
      <input type="search" class="g-input" aria-label={t('cl.ph_search')} placeholder={t('cl.ph_search')} value={query()}
        onInput={e => { setQuery(e.currentTarget.value); setLimit(40) }} />
      <div class="lib-filters"><For each={['all','pinned','live']}>{k =>
        <button aria-pressed={filter() === k} onClick={() => {setFilter(k);setLimit(40)}}>
          {k === 'all' ? t('cust.f_all') : k === 'pinned' ? t('hist.pinned') : tp('pmn.lib_live')}
        </button>
      }</For></div>
    </div>
    <datalist id="lib-sections"><For each={sections()}>{s => <option value={s} />}</For></datalist>
    <div class="lib-list">
      <For each={filtered().slice(0,limit())} fallback={<div class="sb-empty">{tp('pmn.lib_empty')}</div>}>{c =>
        <article class="lib-item">
          <div class="lib-row">
            <button class="lib-open" onClick={() => open(c.id)}>
              <strong>{c.title || t('chl.conversation')}</strong>
              <small>{[place(c),lastTouch(c) && date().format(lastTouch(c))].filter(Boolean).join('  ·  ')}</small>
            </button>
            <Show when={live().has(c.id)}><span class="lib-live"><i class="request-dot" />{queued().has(c.id) ? t('chat.queued') : t('ag.working')}</span></Show>
            <Show when={!code()}><button class="lib-section" title={tp('pmn.lib_move')} aria-expanded={editing() === c.id} onClick={() => edit(editing() === c.id ? null : c.id)}>{tp('pmn.lib_section')} ⌄</button></Show>
            <button aria-pressed={!!c.favorite} title={c.favorite ? t('hist.unpin') : t('hist.pin')} onClick={() => toggleFavorite(c.id)}>{c.favorite ? '★' : '☆'}</button>
            <button title={t('cl.delete')} onClick={() => deleteConversation(c.id)}>×</button>
          </div>
          <Show when={editing() === c.id}>
            <form class="lib-editor" onSubmit={e => { e.preventDefault(); setSection(c.id,e.currentTarget.elements.namedItem('section').value); edit(null) }}>
              <input class="g-input" name="section" list="lib-sections" maxLength="60" aria-label={tp('pmn.lib_move')} placeholder={tp('pmn.lib_move')} value={c.section || ''}
                ref={el => queueMicrotask(() => el.focus())} onKeyDown={e => { if(e.key==='Escape') edit(null) }} />
              <button type="submit">{t('common.save')}</button>
              <Show when={c.section}><button type="button" onClick={() => { setSection(c.id,'');edit(null) }}>{tp('pmn.lib_remove')}</button></Show>
              <button type="button" onClick={() => edit(null)}>{t('btn.cancel')}</button>
            </form>
          </Show>
        </article>
      }</For>
    </div>
    <Show when={filtered().length > limit()}><button class="thread-link" onClick={() => setLimit(n => n + 40)}>{t('cust.show_more').replace('{n}',filtered().length-limit())}</button></Show>
  </div>
}
