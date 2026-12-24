import { modCatalog } from '../services/modCatalog.js'
import ItemMenu from './ItemMenu.jsx'
import '../styles/mods15.css'
import { toast } from './Toaster.jsx'
import { ask } from '../services/dialog.js'
import RepoScout from './RepoScout.jsx'
import { onCleanup as cleanEvent } from 'solid-js'
import { on as listen, SYSTEM_CHANGED } from '../stores/events.js'
/**
 * CustomizePanel.jsx — «Personalizar»: skills, conectores (MCP) y plugins en una sola página, como en Claude.
 * Skills: «Tuyas» = las que has creado; «Descubrir» = las que trae Andromeda (ya activas).
 * Conectores: «Tuyos» = activados; «Descubrir» = el catálogo por activar.
 * Conectores = MCP (por categorías) + CLI (/api/mcp/cli). Plugins = paquetes de skills + conectores (/api/plugins), activables
 * por modo (Andromeda Chat / Code).
 */
import { StateEmpty, StateLoading } from './State'
import { skillTarget, setSkillTarget } from '../stores/usedTarget.js'
import { createEffect, createSignal, createResource, createMemo, For, Show, lazy, Suspense } from 'solid-js'
import { Portal } from 'solid-js/web'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { notifyChange } from '../stores/events.js'
import { errorMessage } from '../services/errors.js'
import PluginDetail from './PluginDetail.jsx'
import { openImportWizard } from '../stores/importwizard.js'
import BrandIcon from './BrandIcon.jsx'
import DiscoverHub, { UnifiedSearch } from './DiscoverHub.jsx'

const SkillImport = lazy(() => import('./SkillImport.jsx'))
const WorkflowBuilder = lazy(() => import('./WorkflowBuilder.jsx'))   // NEW-52: solo se carga al abrirlo
const SkillLearning = lazy(() => import('./SkillLearning.jsx'))       // NEW-01/20/26/63: solo se carga al abrirlo
import { connState } from '../services/brands.js'

const DIR_PAGE = 24
const TINTS = ['blue', 'violet', 'teal', 'amber', 'rose', 'green']
const tintOf = (s) => { let h = 0; for (const c of String(s)) h = (h * 31 + c.charCodeAt(0)) >>> 0; return TINTS[h % TINTS.length] }
const SkillGlyph = () => <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13 3 5 13.5h6L10 21l8-10.5h-6z"/></svg>
const PlugGlyph = () => <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 3v5M15 3v5M6.5 8h11v3a5.5 5.5 0 0 1-11 0zM12 16.5V21"/></svg>
const Plus = () => <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><path d="M8 3v10M3 8h10"/></svg>
const Check = () => <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.5 8.5l3 3 6-7"/></svg>
const Trash = () => <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.8 4.2h10.4M6 4.2V2.8h4v1.4M4.2 4.2l.6 8.3a1 1 0 0 0 1 .9h4.4a1 1 0 0 0 1-.9l.6-8.3"/></svg>
const Minus = () => <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true"><path d="M3 8h10"/></svg>

function tabKey(event) {
  const keys = ['ArrowLeft','ArrowRight','Home','End']
  if (!keys.includes(event.key)) return
  const buttons = [...event.currentTarget.querySelectorAll('[role=tab]')]
  const i = buttons.indexOf(event.target)
  if (i===-1) return
  event.preventDefault()
  const next = [i-1,i+1,0,buttons.length-1][keys.indexOf(event.key)]
  const tab = buttons[(next+buttons.length)%buttons.length]
  tab.focus()
  tab.click()
}

function Seg(props) {
  // Control segmentado con píldora deslizante (--i = índice activo)
  const idx = () => Math.max(0, props.items.findIndex(x => x.id === props.value))
  return (
    <div class="mac-seg cust-seg" role="tablist" onKeyDown={tabKey} aria-label={props.label} style={`--n:${props.items.length};--i:${idx()}`}>
      <span class="mac-seg-thumb" aria-hidden="true" />
      <For each={props.items}>{(it) => (
        <button role="tab" tabindex={props.value===it.id?0:-1} aria-selected={props.value === it.id} class={props.value === it.id ? 'on' : ''} onClick={() => props.onChange(it.id)}>{it.label}</button>
      )}</For>
    </div>
  )
}

function Card(props) {
  return (
    <div class="cust-card" data-mod={props.id} tabindex="0" role="button" onClick={props.onOpen} onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); props.onOpen(e) } }}>
      <span class="cust-ico" data-tint={tintOf(props.id)}>{props.icon}</span>
      <div class="cust-body">
        <div class="cust-name">{props.name}</div>
        <div class="cust-desc">{props.desc}</div>
        <div class="cust-meta">{props.meta}</div>
      </div>
      {props.action}
    </div>
  )
}

export default function CustomizePanel() {
  const [tab, setTab] = createSignal(location.hash.includes('/customize/skills') ? 'skills' : location.hash.includes('/customize/plugins') ? 'plugins' : 'all')
  const [overview] = createResource(() => tab() === 'all', async () => {
    const [discovery, flows] = await Promise.all([
      axios.get('/api/customize/discover', {params:{kind:'skills',context:'',incognito:true}}).catch(()=>null),
      axios.get('/api/workflows').catch(()=>null)
    ])
    return {...discovery?.data, workflows:flows?.data?.workflows || []}
  })
  const [wfTarget,setWfTarget] = createSignal(null)
  const [wfOpen, setWfOpen] = createSignal(false)            // NEW-52: editor de workflows
  const [learnOpen, setLearnOpen] = createSignal(false)      // NEW-63: sesión visible de aprendizaje
  const [scope, setScope] = createSignal('discover')   // UI-02: se abre en Descubrir
  const [q, setQ] = createSignal('')
  const flash = (m) => { toast.info(m) }

  const [skills, { refetch: refetchSkills }] = createResource(async () => { try { return (await axios.get('/api/skills')).data.skills || [] } catch { return [] } })
  const [servers, { refetch: refetchServers, mutate: mutateServers }] = createResource(async () => { try { return (await axios.get('/api/mcp/servers')).data.servers || [] } catch { return [] } })

  const [cli,{refetch:refreshCli}] = createResource(async () => { try { return (await axios.get('/api/mcp/cli')).data } catch { return { profiles: [] } } })
  const [pdata, { refetch: refetchPlugins }] = createResource(async () => { try { return (await axios.get('/api/plugins')).data } catch { return { plugins: [], categories: {} } } })
  const plugins = () => (pdata.latest || {}).plugins || []
  const cats = () => (pdata.latest || {}).categories || {}
  const [dir, { refetch: refetchDir }] = createResource(() => tab() === 'plugins' && scope() === 'discover',
    async () => { try { return (await axios.get('/api/plugins/directory')).data.plugins || [] } catch { return [] } })
  const [dirPage, setDirPage] = createSignal(1)      // UI-02: el directorio se pinta por páginas
  const [detail, setDetail] = createSignal(null)    // {kind, id, item, icon}: ficha abierta
  cleanEvent(listen(SYSTEM_CHANGED, what=>{if(what==='mcp'){refetchServers();refreshCli()}}))
  const [ctype, setCtype] = createSignal('mcp')       // Conectores: MCP | CLI (UI-01: pestañas visibles con recuento)
  const [cstate, setCstate] = createSignal('all')    // UI-01: filtro por estado (todos | conectados | necesitan acción)
  const match = (x) => { const s = q().trim().toLowerCase(); return !s || `${x.name || x.label || x.id} ${x.description || ''}`.toLowerCase().includes(s) }
  createEffect(() => {
    const name = skillTarget()
    if (!name || !skills()) return
    const item = skills().find(s => s.id === name || s.name === name || s.title === name)
    setTab('skills')
    setSkillTarget(null)
    if (item) {
      setScope(item.user_created ? 'yours' : 'discover')
      setDetail({ kind: 'skill', id: item.id, item, icon: <SkillGlyph /> })
    } else setQ(name)
  })
  const [cat, setCat] = createSignal('')            // categoría elegida (filtra skills Y plugins)
  const catOfPlugin = createMemo(() => { const m = new Map(); for (const p of plugins()) { m.set(p.id, p.category); m.set(p.name, p.category) } return m })
  const inCat = (s) => !cat() || catOfPlugin().get(s.plugin) === cat()
  const skillList = createMemo(() => (skills() || []).filter(s => (scope() === 'yours' ? s.user_created : !s.user_created) && inCat(s) && match(s)))
  const connList = createMemo(() => (servers() || []).filter(s => (scope() === 'yours' ? s.enabled : !s.enabled) && match(s) && (scope() !== 'yours' || cstate() === 'all' || (cstate() === 'on' ? connState(s) === 'on' : ['action', 'error'].includes(connState(s))))))
  // Conectores MCP agrupados por categoría (como el directorio de Claude); los sin categoría, al final.
  const connGroups = createMemo(() => {
    const g = new Map()
    for (const c of connList()) { const k = c.category || 'Otros'; if (!g.has(k)) g.set(k, []); g.get(k).push(c) }
    return [...g.entries()].sort((a, b) => (a[0] === 'Otros') - (b[0] === 'Otros') || a[0].localeCompare(b[0]))
  })
  const cliList = createMemo(() => ((cli() || {}).profiles || []).filter(p => (scope() === 'yours' ? p.installed : true) && match(p)))
  // CORE-03: `enabled` es lo que quiere el usuario; `status` lo que pasa de verdad (conectando, requiere clave, error…)
  const connMeta = (s) => s.enabled
    ? (s.connected ? `${t('cust.connected')} · ${s.tool_count || 0} ${t('cust.tools')}`
                   : (s.status_key ? t(s.status_key) : (s.error || t('cust.not_connected'))))
    : [s.auth === 'oauth' ? t('cust.auth_oauth') : ((s.requires_key || []).length ? t('cust.auth_key') : t('cust.by_catalog')),
       s.verified === false ? t('cust.unverified') : ''].filter(Boolean).join(' · ')
  const pluginList = createMemo(() => plugins().filter(p => (scope() === 'yours' ? p.enabled : true) && (!cat() || p.category === cat()) && match(p)))
  const shown = () => dirPage() * DIR_PAGE
  const pluginShown = createMemo(() => (scope() === 'discover' ? pluginList().slice(0, shown()) : pluginList()))
  const dirList = createMemo(() => (dir() || []).filter(p => !p.installed && (!cat() || p.category === cat()) && match(p)))
  const catCounts = createMemo(() => {
    const c = new Map()
    for (const p of [...plugins(), ...(dir() || []).filter(x => !x.installed)]) c.set(p.category || 'other', (c.get(p.category || 'other') || 0) + 1)
    return [...c.entries()].sort((a, b) => b[1] - a[1])
  })
  const CatGrid = () => (
    <Show when={scope() === 'discover' && catCounts().length}>
          <div class="cust-sec">{t('pd.categories')}<Show when={cat()}><button class="cust-clear" onClick={() => setCat('')}>{t('cust.all')}</button></Show></div>
          <div class="cat-grid">
            <For each={catCounts()}>{([c, n]) => (
              <button class="cat-tile" classList={{ on: cat() === c }} onClick={() => { setCat(cat() === c ? '' : c); setDirPage(1); document.querySelector('.cust-title')?.scrollIntoView({ block: 'start' }) }}>
                <span class="cat-ico" data-tint={tintOf(c)} aria-hidden="true"><PlugGlyph /></span>
                <span class="cat-name">{cats()[c] || c}</span><span class="cat-n">{n}</span>
              </button>
            )}</For>
          </div>
    </Show>
  )
  const [ibusy, setIbusy] = createSignal('')
  async function install(p) {
    setIbusy(p.id)
    try {
      const r = (await axios.post('/api/plugins/install', { id: p.id })).data
      // SEC-10: el plugin entra apagado; si el escáner encontró algo grave, queda en cuarentena y se dice
      flash(r.quarantine ? '⚠ ' + t('cust.installed_quarantine').replace('{p}', p.name).replace('{n}', r.scan?.high ?? '?')
                         : '✓ ' + t('cust.installed').replace('{p}', p.name))
      await refetchPlugins(); refetchDir(); refetchSkills(); notifyChange('skills')
    }
    catch (e) { flash(errorMessage(e)) } finally { setIbusy('') }
  }
  // UX-004: inicio de «Descubrir» (Para ti · Nuevas · Destacadas · categorías) cuando no hay búsqueda ni categoría elegida
  const showHub = () => scope() === 'discover' && !q() && !cat()
  const openFound = (it) => {
    if (tab() === 'skills') { const s = (skills() || []).find(x => x.id === it.id) || it; setDetail({ kind: 'skill', id: it.id, item: s, icon: <SkillGlyph /> }); return }
    const p = plugins().find(x => x.id === it.id)
    if (p) { setDetail({ kind: 'plugin', id: p.id, item: p, icon: <PlugGlyph /> }); return }
    const d = (dir() || []).find(x => x.id === it.id); const u = d && (d.homepage || d.source?.url)
    if (u) axios.post('/api/system/open-url', { url: u }).catch(() => {})
  }
  const addFound = (it) => { if (tab() === 'plugins') { const d = (dir() || []).find(x => x.id === it.id); if (d) install(d) } }
  const modeLabel = (ms) => (ms || []).map(m => (m === 'code' ? t('mode.code') : t('mode.chat'))).join(' · ')
  const [pbusy, setPbusy] = createSignal('')
  async function setPlugin(p, enabled, modes) {
    setPbusy(p.id)
    const enviar = (extra) => axios.post(`/api/plugins/${p.id}`, { enabled, modes: modes || p.active_modes, ...extra })
    try {
      try { await enviar({}) } catch (e) {
        if (e?.response?.status !== 409 || !await ask(t('err.plugin_quarantine'))) throw e
        await enviar({ approve_quarantine: true })             // SEC-10: aprobación específica para un plugin en cuarentena
      }
      await refetchPlugins(); refetchSkills(); notifyChange('skills')
    }
    catch (e) { flash(errorMessage(e)) } finally { setPbusy('') }
  }

  // ── Detalle / creación de skills
  const [sheet, setSheet] = createSignal(null)   // {kind:'skill', s, body} | {kind:'new'}
  const [form, setForm] = createSignal({ name: '', description: '', triggers: '', body: '' })
  const [err, setErr] = createSignal('')
  const [closing, setClosing] = createSignal(false)
  const closeSheet = () => { setClosing(true); setTimeout(() => { setSheet(null); setClosing(false); setErr('') }, 180) }
  async function saveSkill() {
    const f = form()
    if (!f.name.trim() || !f.description.trim()) { setErr(t('skills.need_fields')); return }
    try {
      await axios.post('/api/skills/user', { id: f.name, ...f })
      setForm({ name: '', description: '', triggers: '', body: '' })
      closeSheet(); refetchSkills(); notifyChange('skills'); setScope('yours')
    } catch (e) { setErr(errorMessage(e) || 'Error') }
  }
  async function removeSkill(s, ev) {
    ev.stopPropagation()
    try { await axios.delete(`/api/skills/user/${encodeURIComponent(s.id)}`); refetchSkills(); notifyChange('skills') } catch (e) { flash(errorMessage(e)) }
  }

  // ── Conectores
  const [busy, setBusy] = createSignal('')
  async function toggleConn(s, ev) {
    ev.stopPropagation()
    setBusy(s.id)
    try {
      const r = await axios.put(`/api/mcp/servers/${s.id}`, { enabled: !s.enabled })
      const texto = r.data.message_key ? t(r.data.message_key).replace('{count}', r.data.message_args?.count ?? '') : (r.data.message || '')
      flash((r.data.connected ? '✓ ' : '') + (texto || t('mcp.done')))
      await refetchServers(); notifyChange('mcp')
    } catch (e) { flash(errorMessage(e)) } finally { setBusy('') }
  }
  async function reconnectConn(s, ev) {
    ev?.stopPropagation()
    setBusy(s.id)
    try {
      const r = (await axios.post(`/api/mcp/servers/${s.id}/reconnect`)).data
      flash((r.connected ? '✓ ' : '') + t(r.status_key || 'mcp.done'))
      await refetchServers(); notifyChange('mcp')
    } catch (e) { flash(errorMessage(e)) } finally { setBusy('') }
  }

  const [adding,setAdding] = createSignal(null)
  const [importing,setImporting] = createSignal(false)
  const [expandedGroups,setExpandedGroups] = createSignal({})
  const addItems = () => [
    {id:'plugins',label:t('cust.tab_plugins')},
    {id:'connectors',label:t('cust.tab_connectors')},
    {id:'create',label:t('skills.create')},
    {id:'zip',label:t('lib16.import')},
    {id:'wizard',label:t('imp.open')},
    {id:'workflow',label:t('wf.title')},
  ]
  function add(id, target=null) {
    setWfTarget(target)
    setAdding(null)
    if (id==='wizard') return openImportWizard()
    setQ('');setCat('');setScope('discover');setDirPage(1)
    setTab(['plugins','connectors'].includes(id) ? id : 'skills')
    if(id==='connectors')setCtype('mcp')
    setImporting(id==='zip')
    setWfOpen(id==='workflow')
    if(id==='create')setSheet({kind:'new'})
  }

  let lastScroll = 0, lastCard, lastGroup
  function transition(source, update, target) {
    if(!source || !document.startViewTransition || document.body.classList.contains('no-anim') ||
       matchMedia('(prefers-reduced-motion: reduce)').matches) return update()
    let node = source
    node.style.viewTransitionName='mod-detail'
    const move = document.startViewTransition(()=>{
      node.style.removeProperty('view-transition-name')
      update()
      node=target()
      if(node)node.style.viewTransitionName='mod-detail'
    })
    move.finished.finally(()=>node?.style.removeProperty('view-transition-name'))
  }
  function originalRow() {
    return [...document.querySelectorAll('.mods15 [data-mod]')].find(el=>
      el.dataset.mod===lastCard?.dataset.mod && el.closest('section')?.dataset.group===lastGroup)
  }
  function modIcon(item) {
    if (item.modType==='connector') return <BrandIcon id={item.id} name={item.name} />
    return item.modType==='plugin' ? <PlugGlyph /> : <SkillGlyph />
  }
  function inspectPlugin(item, event) {
    if (['workflow','proposal'].includes(item.modType)) return add('workflow',item)
    if (item.modType==='connector') item = {...item,modes:['chat','code']}
    lastCard = event.currentTarget
    lastGroup = lastCard.closest('section')?.dataset.group
    let host = lastCard
    while (host.parentElement && !/scroll|auto/.test(getComputedStyle(host).overflowY)) host = host.parentElement
    lastScroll = host.scrollTop
    transition(lastCard,()=>setDetail({kind:item.modType, id:item.id, item, icon:modIcon(item)}),()=>document.querySelector('.mod-detail16'))
  }
  function returnToMods() {
    const restore = () => {
      setDetail(null)
      const row = originalRow()
      lastCard = null
      refetchPlugins().then(()=>{
        if (!row || row.isConnected || document.activeElement!==document.body) return
        const current = [...document.querySelectorAll('.mods15 [data-mod]')].find(el=>
          el.dataset.mod===row.dataset.mod && el.closest('section')?.dataset.group===lastGroup)
        current?.focus({preventScroll:true})
      })
      if (!row) return
      let host = row
      while (host.parentElement && !/scroll|auto/.test(getComputedStyle(host).overflowY)) host = host.parentElement
      host.scrollTop = lastScroll
      row.focus({ preventScroll:true })
    }
    if(lastCard) transition(document.querySelector('.mod-detail16'), restore, () => document.activeElement?.closest('[data-mod]'))
    else restore()
  }
  function ModsGroup(props) {
    const expanded = () => !!expandedGroups()[props.group]
    const setExpanded = value => setExpandedGroups(old=>({...old,[props.group]:value}))
    return <section data-group={props.group}>
      <div class="cust-sec">{props.title}
        <Show when={props.items.length > 4}><button class="cust-clear" aria-expanded={expanded()} onClick={()=>setExpanded(!expanded())}>{t(expanded()?'lib15.less':'ux.discover.see_all')}</button></Show>
      </div>
      <Show when={props.items.length} fallback={<div class="cust-note">{props.empty || t('ux.discover.empty')}</div>}>
        <div class={props.category ? 'cat-grid' : 'cust-grid'}>
          <For each={expanded() ? props.items : props.items.slice(0,4)}>{item => props.category ?
            <button class="cat-tile" onClick={()=>{setQ('');setScope('discover');setTab('plugins');setCat(item.slug);setDirPage(1)}}>
              <span class="cat-name">{item.label}</span><span class="cat-n">{item.count}</span>
            </button> :
            <Card id={item.modType+'-'+item.id} icon={modIcon(item)} name={item.name} desc={item.description}
              meta={[item.modType==='connector' ? 'MCP' : t(({skill:'cust.tab_skills',plugin:'cust.tab_plugins',workflow:'wf.title',proposal:'wf.from_skill'})[item.modType]), item.category_label || item.category].filter(Boolean).join(' · ')}
              onOpen={e=>inspectPlugin(item,e)} />
          }</For>
        </div>
      </Show>
    </section>
  }
  const catalog = createMemo(() => modCatalog(plugins(), skills() || [], servers() || [], overview() || {}, cats(), match))
  const tabs = () => [{ id: 'all', label:t('art.f_all') }, { id: 'skills', label: t('cust.tab_skills') }, { id: 'connectors', label: t('cust.tab_connectors') }, { id: 'plugins', label: t('cust.tab_plugins') }]
  const scopes = () => [{ id: 'yours', label: t('cust.yours') }, { id: 'discover', label: t('cust.discover') }]

  return (
    <Show when={!detail()} fallback={
      <div class="panel-page mac-page cust-page mod-detail16">
        <PluginDetail kind={detail().kind} id={detail().id} item={detail().item} icon={detail().icon} backLabel={t('cust.title')}
          onBack={returnToMods} onChanged={() => refetchSkills()}
          onToggle={detail().kind === 'connector' ? async () => { await toggleConn(detail().item, { stopPropagation() {} }); const n = (servers() || []).find(x => x.id === detail().id); if (n) setDetail({ ...detail(), item: n }) } : undefined} />
      </div>}>
    <div class="panel-page mac-page cust-page">
      <h1 class="cust-title">{t('cust.title')}</h1>

      <Show when={importing() && tab()==='skills'}>
        <section class="mod-import16">
          <button class="mac-iconbtn" aria-label={t('common.close')} onClick={()=>setImporting(false)}>×</button>
          <strong>{t('lib16.import')}</strong>
          <Suspense fallback={<StateLoading inline/>}><SkillImport onDone={()=>{refetchSkills();notifyChange('skills')}}/></Suspense>
        </section>
      </Show>
      <div class="cust-bar">
        <Seg items={tabs()} value={tab()} onChange={setTab} label={t('cust.title')} />
        <Show when={true}>
          <Show when={tab() !== 'all'}>
          <span class="cust-vsep" aria-hidden="true" />
          <Seg items={scopes()} value={scope()} onChange={(v) => { setScope(v); setCat('') }} label={t('cust.scope')} />
          </Show>
          <span class="cust-grow" />
          <label class="cust-search">
            <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><circle cx="7" cy="7" r="4.5"/><path d="M10.5 10.5 14 14"/></svg>
            <input type="search" value={q()} onInput={(e) => { setQ(e.target.value); setDirPage(1) }} placeholder={t('cust.search')} aria-label={t('cust.search')} />
          </label>
          <Show when={tab() === 'all'}>
            <button class="cust-add" data-testid="mods-add" aria-haspopup="menu" aria-expanded={!!adding()} onClick={e=>setAdding(e.currentTarget)}><Plus />{t('cust.add')} ▾</button>
            <Show when={adding()}><ItemMenu anchor={adding()} items={addItems()} onPick={add} onClose={()=>setAdding(null)}/></Show>
          </Show>
          <Show when={tab() === 'skills'}>
            <button class="cust-add" onClick={() => setSheet({ kind: 'new' })}><Plus />{t('cust.add')}</button>
            <button class="cust-add ghost" data-testid="open-import-wizard" onClick={openImportWizard}>{t('imp.open')}</button>
            <button class="cust-add ghost" data-testid="wf-open" aria-expanded={wfOpen()} onClick={() => setWfOpen(!wfOpen())}>{t('wf.title')}</button>
            <button class="cust-add ghost" data-testid="learn-open" aria-expanded={learnOpen()} onClick={() => setLearnOpen(!learnOpen())}>{t('learn.title')}</button>
          </Show>
          <Show when={tab() === 'connectors' && ctype() === 'mcp'}>
            <button class="cust-add ghost" onClick={async () => { try { await axios.post('/api/mcp/reload'); flash('✓ ' + t('mcp.reconnected')); refetchServers(); notifyChange('mcp') } catch (e) { flash(errorMessage(e)) } }}>{t('mcp.reconnect')}</button>
          </Show>
        </Show>
      </div>

      <Show when={tab() === 'connectors'}>
        <RepoScout/>
        <div class="cust-subbar">
          <div class="cust-subtabs" role="tablist" aria-label={t('cust.tab_connectors')}>
            <button role="tab" id="ctab-mcp" tabindex={ctype() === 'mcp' ? 0 : -1} aria-selected={ctype() === 'mcp'} class={ctype() === 'mcp' ? 'on' : ''} onClick={() => setCtype('mcp')}>{t('cust.conn_mcp')} <span class="cust-count">{(servers() || []).length}</span></button>
            <button role="tab" id="ctab-cli" tabindex={ctype() === 'cli' ? 0 : -1} aria-selected={ctype() === 'cli'} class={ctype() === 'cli' ? 'on' : ''} onClick={() => (setCtype('cli'),setScope('discover'))}>{t('cust.conn_cli')} <span class="cust-count">{((cli() || {}).profiles || []).length}</span></button>
          </div>
          <Show when={ctype() === 'mcp' && scope() === 'yours'}>
            <div class="cust-chips" role="group" aria-label={t('cust.f_aria')}>
              <For each={[['all', 'cust.f_all'], ['on', 'cust.f_on'], ['action', 'cust.f_action']]}>{([id, k]) => (
                <button class={`cust-chip${cstate() === id ? ' on' : ''}`} aria-pressed={cstate() === id} onClick={() => setCstate(id)}>{t(k)}</button>
              )}</For>
            </div>
          </Show>
        </div>
      </Show>

      {/* NEW-64: con texto en la búsqueda de «Descubrir», una sola búsqueda local en skills, plugins y servidores MCP
          (instalado primero, disponible aparte; ver no descarga; instalar pasa por revisión) */}
      <Show when={scope() === 'discover' && q().trim()}>
        <UnifiedSearch q={q().trim()} onOpen={openFound} onChanged={() => { refetchServers(); notifyChange('mcp') }}
          onInstallPlugin={(it) => install({ id: it.id, name: it.name })} />
      </Show>

      <Show when={tab() === 'all'}>
        <Show when={!overview.loading && (pdata.latest || !pdata.loading)} fallback={<StateLoading />}>
          <div class="mods15">
            <ModsGroup group="mine" title={t('lib15.mine')} items={catalog().mine} empty={t('cust.plugins_none_on')} />
            <ModsGroup group="popular" title={t(overview()?.popular_label === 'popular' ? 'ux.discover.popular' : 'ux.discover.featured')} items={catalog().featured} />
            <ModsGroup group="flows" title={t('lib15.workflows')} items={catalog().flows} empty={t('lib15.noUsage')} />
            <ModsGroup group="new" title={t('ux.discover.new')} items={catalog().recent} />
            <ModsGroup group="categories" category title={t('ux.discover.categories')} items={catalog().categories} />
          </div>
        </Show>
      </Show>
      {/* ── Skills ── */}
      <Show when={tab() === 'skills'}>
        <Show when={wfOpen()}><Suspense><WorkflowBuilder target={wfTarget()} /></Suspense></Show>
        <Show when={learnOpen()}><Suspense><SkillLearning skills={skills()} onChanged={refetchSkills} /></Suspense></Show>
        <Show when={showHub()}><DiscoverHub kind="skills" icon={<SkillGlyph />} onOpen={openFound} onAdd={addFound} /></Show>
        <div class="cust-sec">{scope() === 'yours' ? t('cust.sec_mine') : t('cust.sec_builtin')}</div>
        <Show when={!skills.loading} fallback={<StateLoading />}>
          <Show when={skillList().length > 0} fallback={
            <StateEmpty icon={<SkillGlyph />} title={scope() === 'yours' ? t('cust.empty_skills') : t('cust.empty_search')}
              cause={scope() === 'yours' && !q() ? t('cust.empty_skills_hint') : ''}
              action={scope() === 'yours' && !q() ? { icon: <Plus />, label: t('skills.create'), onClick: () => setSheet({ kind: 'new' }) } : null} />
          }>
            <div class="cust-grid">
              <For each={skillList()}>{(s) => (
                <Card id={s.id} icon={<SkillGlyph />} name={s.name} desc={s.description} meta={[s.user_created ? t('cust.by_you') : (s.plugin ? `Plugin · ${s.plugin}` : t('cust.by_andromeda')), modeLabel(s.modes)].filter(Boolean).join(' · ')}
                  onOpen={() => setDetail({ kind: 'skill', id: s.id, item: s, icon: <SkillGlyph /> })}
                  action={s.user_created
                    ? <button class="cust-act danger" title={t('skills.delete')} aria-label={t('skills.delete')} onClick={(e) => removeSkill(s, e)}><Trash /></button>
                    : <span class="cust-act on" title={t('cust.active')} aria-label={t('cust.active')}><Check /></span>} />
              )}</For>
            </div>
          </Show>
        </Show>
        <CatGrid />
      </Show>

      {/* ── Conectores: MCP (por categorías) y CLI ── */}
      <Show when={tab() === 'connectors' && ctype() === 'mcp'}>
        <Show when={!servers.loading} fallback={<StateLoading />}>
          <Show when={connList().length > 0} fallback={
            <StateEmpty icon={<PlugGlyph />} title={scope() === 'yours' ? t('cust.empty_conn') : t('cust.empty_search')}
              cause={scope() === 'yours' && !q() ? t('cust.empty_conn_hint') : ''} />
          }>
            <For each={connGroups()}>{([cat, items]) => (
              <>
                <div class="cust-sec">{cat} <span class="cust-count">{items.length}</span></div>
                <div class="cust-grid">
                  <For each={items}>{(s) => (
                    <Card id={s.id} icon={<BrandIcon id={s.id} name={s.label || s.id} />} name={s.label || s.id} desc={s.description}
                      meta={<><span class="st-dot" data-st={connState(s)} role="img" aria-label={t('cust.st_' + connState(s))} />{connMeta(s)}</>}
                      onOpen={() => setDetail({ kind: 'connector', id: s.id, item: { ...s, name: s.label || s.id, modes: ['chat', 'code'] }, icon: <BrandIcon id={s.id} name={s.label || s.id} /> })}
                      action={<span style="display:inline-flex;gap:4px">
                        <Show when={s.enabled && !s.connected && s.status === 'error'}>
                          <button class="cust-act" disabled={busy() === s.id} title={t('mcp.reconnect')} aria-label={t('mcp.reconnect')} onClick={(e) => reconnectConn(s, e)}>↻</button>
                        </Show>
                        <button class={`cust-act${s.enabled ? ' danger' : ''}`} disabled={busy() === s.id} title={s.enabled ? t('cust.disable') : t('cust.enable')} aria-label={s.enabled ? t('cust.disable') : t('cust.enable')} onClick={(e) => toggleConn(s, e)}>
                        {busy() === s.id ? <span class="spin" style="width:12px;height:12px" /> : (s.enabled ? <Minus /> : <Plus />)}</button></span>} />
                  )}</For>
                </div>
              </>
            )}</For>
          </Show>
        </Show>
      </Show>
      <Show when={tab() === 'connectors' && ctype() === 'cli'}>
        <div class="cust-note" role="note">{t('cust.cli_note')}</div>
        <Show when={!cli.loading} fallback={<StateLoading />}>
          <Show when={cliList().length > 0} fallback={<div class="cust-note">{t('cust.empty_search')} <button class="ui-btn" onClick={()=>{setScope('discover');setQ('');refreshCli()}}>{t('cli.profiles')}</button></div>}>
            <div class="cust-grid">
              <For each={cliList()}>{(p) => (
                <Card id={p.id} icon={<BrandIcon id={p.id} name={p.label} />} name={p.label} desc={p.description}
                  meta={[p.category, p.readonly ? t('cust.cli_readonly') : '', p.installed ? t('cust.cli_installed') : `${t('cust.cli_missing')}${p.install ? ` · ${p.install}` : ''}`].filter(Boolean).join(' · ')}
                  onOpen={() => { if (p.docs) axios.post('/api/system/open-url', { url: p.docs }).catch(() => {}) }}
                  action={<span class={`cust-act${p.installed ? ' on' : ''}`} title={p.installed ? t('cust.cli_installed') : t('cust.cli_missing')} aria-label={p.installed ? t('cust.cli_installed') : t('cust.cli_missing')}>{p.installed ? <Check /> : <Minus />}</span>} />
              )}</For>
            </div>
          </Show>
        </Show>
      </Show>

      {/* ── Plugins: «Tuyos» = activos; «Descubrir» = categorías + todos (Andromeda, Anthropic) + directorio de terceros ── */}
      <Show when={tab() === 'plugins'}>
        <Show when={showHub()}><DiscoverHub kind="plugins" icon={<PlugGlyph />} onOpen={openFound} onAdd={addFound} /></Show>
        <div class="cust-sec">{scope() === 'yours' ? t('cust.plugins_on') : t('cust.tab_plugins')} <span class="cust-count">{pluginList().length}</span></div>
        <Show when={pdata.latest || !pdata.loading} fallback={<StateLoading />}>
          <Show when={pluginList().length > 0} fallback={<StateEmpty icon={<PlugGlyph />} title={scope() === 'yours' ? t('cust.plugins_none_on') : t('cust.empty_search')} />}>
            <div class="cust-grid">
              <For each={pluginShown()}>{(p) => (
                <Card id={p.id} icon={<PlugGlyph />} name={p.name} desc={p.description}
                  meta={[p.author, p.category_label || p.category, t('pd.n_skills').replace('{n}', p.skills.length + (p.commands || []).length), p.enabled ? modeLabel(p.active_modes || p.modes) : ''].filter(Boolean).join(' · ')}
                  onOpen={() => setDetail({ kind: 'plugin', id: p.id, item: p, icon: <PlugGlyph /> })}
                  action={<button class={`cust-act${p.enabled ? ' danger' : ''}`} disabled={pbusy() === p.id} title={p.enabled ? t('cust.disable') : t('cust.enable')}
                    aria-label={p.enabled ? t('cust.disable') : t('cust.enable')} onClick={(e) => { e.stopPropagation(); setPlugin(p, !p.enabled) }}>
                    {pbusy() === p.id ? <span class="spin" style="width:12px;height:12px" /> : (p.enabled ? <Minus /> : <Plus />)}</button>} />
              )}</For>
            </div>
          </Show>
        </Show>
        <Show when={scope() === 'discover' && dirList().length}>
          <div class="cust-sec">{t('cust.directory')} <span class="cust-count">{dirList().length}</span></div>
          <div class="cust-note" role="note">{t('cust.directory_note')}</div>
          <div class="cust-grid">
            <For each={dirList().slice(0, shown())}>{(p) => (
              <Card id={p.id} icon={<PlugGlyph />} name={p.name} desc={p.description} meta={[p.author, cats()[p.category] || p.category].filter(Boolean).join(' · ')}
                onOpen={() => { const u = p.homepage || p.source?.url; if (u) axios.post('/api/system/open-url', { url: u }).catch(() => {}) }}
                action={<button class="cust-act" disabled={ibusy() === p.id} title={t('cust.install')} aria-label={t('cust.install')} onClick={(e) => { e.stopPropagation(); install(p) }}>
                  {ibusy() === p.id ? <span class="spin" style="width:12px;height:12px" /> : <Plus />}</button>} />
            )}</For>
          </div>
        </Show>
        <Show when={scope() === 'discover' && (pluginList().length > shown() || dirList().length > shown())}>
          <button class="cust-more" onClick={() => setDirPage(dirPage() + 1)}>{t('cust.show_more').replace('{n}', Math.max(0, pluginList().length - shown()) + Math.max(0, dirList().length - shown()))}</button>
        </Show>
        {/* UI-02: con una categoría elegida se ven también sus skills; las categorías van al final */}
        <Show when={scope() === 'discover' && cat() && skillList().length}>
          <div class="cust-sec">{t('cust.cat_skills')} <span class="cust-count">{skillList().length}</span></div>
          <div class="cust-grid">
            <For each={skillList()}>{(s) => (
              <Card id={s.id} icon={<SkillGlyph />} name={s.name} desc={s.description} meta={[s.plugin ? `Plugin · ${s.plugin}` : t('cust.by_andromeda'), modeLabel(s.modes)].filter(Boolean).join(' · ')}
                onOpen={() => setDetail({ kind: 'skill', id: s.id, item: s, icon: <SkillGlyph /> })}
                action={<span class="cust-act on" title={t('cust.active')} aria-label={t('cust.active')}><Check /></span>} />
            )}</For>
          </div>
        </Show>
        <CatGrid />
      </Show>

      {/* ── Hoja de detalle / creación ── */}
      <Show when={sheet()}>
        <Portal>
          <div class="cust-veil" classList={{ out: closing() }} onClick={closeSheet} />
          <div class="cust-sheet" classList={{ out: closing() }} role="dialog" aria-modal="true" onKeyDown={(e) => { if (e.key === 'Escape') closeSheet() }}>
            <div class="cust-sheet-head">
              <div class="cust-sheet-title">{sheet().kind === 'new' ? t('skills.create') : sheet().s.name}</div>
              <button class="ctl-close" aria-label={t('a11y.close')} title={t('a11y.close')} onClick={closeSheet}>
                <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 3l10 10M13 3 3 13" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>
              </button>
            </div>
            <Show when={sheet().kind === 'skill'}>
              <p class="cust-sheet-desc">{sheet().s.description}</p>
              <pre class="cust-sheet-body">{sheet().body || '…'}</pre>
            </Show>
            <Show when={sheet().kind === 'new'}>
              <div class="cust-form">
                <input aria-label={t('skills.f_name')} placeholder={t('skills.f_name')} value={form().name} onInput={(e) => setForm({ ...form(), name: e.target.value })} />
                <input aria-label={t('skills.f_desc')} placeholder={t('skills.f_desc')} value={form().description} onInput={(e) => setForm({ ...form(), description: e.target.value })} />
                <input aria-label={t('skills.f_triggers')} placeholder={t('skills.f_triggers')} value={form().triggers} onInput={(e) => setForm({ ...form(), triggers: e.target.value })} />
                <textarea rows="6" aria-label={t('skills.f_body')} placeholder={t('skills.f_body')} value={form().body} onInput={(e) => setForm({ ...form(), body: e.target.value })} />
                <Show when={err()}><div class="cust-err">{err()}</div></Show>
                <div class="cust-form-foot"><button class="cust-add" onClick={saveSkill}>{t('skills.save')}</button></div>
              </div>
            </Show>
          </div>
        </Portal>
      </Show>
    </div>
    </Show>
  )
}
