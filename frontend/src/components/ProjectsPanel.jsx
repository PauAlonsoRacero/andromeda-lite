import { t as t17 } from './../stores/i18n.js'
import ExpandableSearch from './ExpandableSearch.jsx'
import ProjectSchedule from './ProjectSchedule.jsx'
import '../styles/projects16.css'
import { ask } from '../services/dialog.js'
import { projectPinned as pinned, toggleProjectPin } from '../stores/projectPins.js'
import GuideLink from './GuideLink.jsx'
/**
 * ProjectsPanel.jsx — Proyectos funcionales estilo Claude.
 * Crear, entrar, añadir instrucciones de contexto, ver conversaciones, eliminar.
 * Lote UI-C: lista con búsqueda, orden y vista cuadrícula/lista (tarjetas con descripción, actividad, conversaciones y
 * archivos) y menú por tarjeta (abrir, renombrar, eliminar con confirmación).
 * Página de un proyecto: ruta con menú «···», título, compositor, recientes y cuatro filas a la derecha (instrucciones,
 * contexto, memoria y programado). Perfiles de agente y convenciones se gestionan en Configuración → Memoria.
 */
import '../styles/projects-ui7.css'   // UI7: se carga con la página (no engorda el arranque)
import '../styles/project-page.css'   // página de un proyecto
import { StateEmpty, StateLoading } from './State'
import axios from 'axios'
import { openPreview } from '../stores/preview.js'
import { filterProjects, normMode } from '../stores/appMode.js'
import { createMemo, createSignal, createEffect, onCleanup, For, Show, lazy, Suspense } from 'solid-js'
import { requestedProject, requestProject } from '../stores/projectNav.js'
import { conversations, loadConversation } from '../stores/chat.js'
import { t, lang } from '../stores/i18n.js'
import { setSendRequest, projectTopic } from '../stores/chat.js'
import { topicLines } from '../services/work17.js'
import { ENTRY_MAX } from '../services/prompthistory.js'
import OrbitIcon from './OrbitIcon.jsx'
const Power = lazy(() => import('./ChatSettings.jsx'))
import ItemMenu from './ItemMenu.jsx'
import { syncOnStart, pushChanges } from '../services/projectsSync.js'
import { summarize, sectionState, groupRuns, fmtSize, listProjects, lastActivity, projectName } from '../services/projectview.js'
import SettingsFold from './SettingsFold.jsx'
import { micAvailable } from '../services/voice.js'
import { ago, createDictation, load, persist, shortDate } from '../services/projectPage.js'
import ProjectContext from './ProjectContext.jsx'
import { tp } from '../services/pmnText.js'
const CoordinatorBoard = lazy(() => import('./CoordinatorBoard.jsx'))   // PMN-011: opt-in, solo se carga al desplegarlo
import Icon from './Icon.jsx'

const IconFolder = () => <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
export default function ProjectsPanel(props) {
  const [projects, setProjects] = createSignal(load())
  const [editing, edit] = createSignal(null)
  const [archived, showArchived] = createSignal(false)
  const [undoId, setUndo] = createSignal(null)
  const [coord, setCoord] = createSignal(null)
  const [powerOpen, showPower] = createSignal(false)
  const [models, setModels] = createSignal([])
  const [config, setConfig] = createSignal(null)
  const [model, setModel] = createSignal('')
  const level = () => config()?.specialist_levels?.generalist || 'auto'
  const [waiting, setWaiting] = createSignal(false)
  let timer
  const loader = setTimeout(()=>setWaiting(true),400)
  onCleanup(()=>{clearTimeout(timer);clearTimeout(loader)})
  function archive(id,value) {
    rearrange(()=>save(projects().map(p=>p.id===id?{...p,preferences:{...p.preferences,archived:value}}:p)))
    clearTimeout(timer)
    setUndo(value?id:null)
    if(value) timer=setTimeout(()=>setUndo(null),4000)
  }
  async function action(id,pr) {
    setCardMenu(null)
    if(id==='details'){
      edit(pr.id);setName(pr.name);setNewDesc(pr.description || '');setCreating(true)
    } else if(id==='archive') archive(pr.id,!archived())
    else if(id==='folder'){
      try {
        const res=await axios.post('/api/projects/'+encodeURIComponent(pr.id)+'/open-folder')
        if(!res.data.opened)setConflict(t('err.project_file'))
      } catch {setConflict(t('err.project_file'))}
    } else if(id==='coord' && await ask(t('pmn.coord.enable')+' — '+t('pj.coord_note'))){
      try {
        await axios.post('/api/coordinator/'+encodeURIComponent(pr.id)+'/enable',{enabled:true})
        openProject(pr);setCoordOpen(true)
      } catch {setConflict(t('err.retry'))}
    }
  }
  createEffect(()=>{
    const pr=cardMenu()?.p
    setCoord(null)
    if(!pr)return
    axios.get('/api/projects/'+encodeURIComponent(pr.id)+'/files').then(r=>setCounts(prev=>({...prev,[pr.id]:r.data.files?.length||0}))).catch(()=>setCounts(prev=>({...prev,[pr.id]:0})))
    let stale=false
    onCleanup(()=>{stale=true})
    axios.get('/api/coordinator/'+encodeURIComponent(pr.id)+'/board').then(r=>{
      if(!stale)setCoord(r.data.enabled)
    }).catch(()=>{})
  })
  const [creating, setCreating] = createSignal(false)
  const [name, setName] = createSignal('')
  const [newDesc, setNewDesc] = createSignal('')
  // Lote UI-C: lista (buscar, ordenar, vista) y menú de cada tarjeta
  const [q, setQ] = createSignal('')
  const orders = ['recent','created','name','type']
  let savedOrder
  try { savedOrder = JSON.parse(localStorage.getItem('andromeda.project.sort')) } catch { savedOrder = null }
  const [sortBy, setSortBy] = createSignal(orders.includes(savedOrder?.id) ? savedOrder.id : 'recent')
  const [reverse, setReverse] = createSignal(savedOrder?.reverse === true)
  const [sortAnchor, setSortAnchor] = createSignal(null)
  const sortLabel = id => t('pj.order_' + id)
  function rearrange(change) {
    if(matchMedia('(prefers-reduced-motion: reduce)').matches || !Element.prototype.animate) return change()
    const before = new Map(Array.from(document.querySelectorAll('.pj-cards .pj-card'), e=>[e,e.getBoundingClientRect()]))
    change()
    requestAnimationFrame(()=>{
      let i=0
      for(const [el,from] of before){
        if(!el.isConnected) continue
        const to=el.getBoundingClientRect()
        if(to.bottom<0 || to.top>innerHeight || (from.x===to.x&&from.y===to.y))continue
        el.animate([{transform:'translate('+(from.x-to.x)+'px,'+(from.y-to.y)+'px)'},{transform:'translate(0,0)'}],{duration:240,delay:30*i++,easing:'ease-in-out',fill:'backwards'})
        if(i===8)break
      }
    })
  }
  function changeOrder(id, reversed = false) {
    rearrange(()=>applyOrder(id,reversed))
  }
  function applyOrder(id,reversed) {
    setSortBy(id)
    setReverse(reversed)
    setSortAnchor(null)
    try { localStorage.setItem('andromeda.project.sort', JSON.stringify({ id, reverse: reversed })) } catch { /* solo sesión */ }
  }
  const [cardMenu, setCardMenu] = createSignal(null)   // { p, rect }
  const [renamingId, setRenamingId] = createSignal(null)
  const [counts, setCounts] = createSignal({})         // id → nº de archivos (se lee del servidor al abrir la lista)
  const [openId, setOpenId] = createSignal(null)   // proyecto abierto
  const [coordOpen, setCoordOpen] = createSignal(false)   // PMN-011: el tablero del coordinador se carga al desplegarlo
  const [instructions, setInstructions] = createSignal('')
  const [schedEnabled, setSchedEnabled] = createSignal(false)
  const [schedDate, setSchedDate] = createSignal('')
  const [schedTime, setSchedTime] = createSignal('')
  const [schedConditions, setSchedConditions] = createSignal('')
  const [memory, setMemory] = createSignal('')

  const [conflict, setConflict] = createSignal('')
  // P63: columna lateral ocultable (se recuerda por usuario; en ventanas estrechas pasa bajo el compositor)
  const leerInspector = () => { try { return localStorage.getItem('andromeda_pj_inspector') !== '0' } catch { return true } }
  const [inspector,setInspector] = createSignal(leerInspector())
  function toggleInspector() {
    const v=!inspector()
    setInspector(v)
    try { localStorage.setItem('andromeda_pj_inspector', v?'1':'0') } catch { /* sin almacenamiento */ }
  }
  const [budget,setBudget]=createSignal(null)
  const health=()=>budget().instruction_tokens/Math.max(1,budget().rag_cap_tokens)
  const [review,setReview]=createSignal(null)
  function reviewRule(file,diff){
    return new Promise(resolve=>setReview({file,diff,resolve}))
  }
  function decide(value){
    const req=review()
    setReview(null)
    req?.resolve(value)
  }
  onCleanup(()=>decide(false))
  const [cargandoArchivos, setCargandoArchivos] = createSignal(false)
  // UI-05: ejecuciones del proyecto (solo lectura, las calcula el servidor por chat); se refrescan mientras el proyecto está abierto
  const [runs, setRuns] = createSignal([])
  const [runsOk, setRunsOk] = createSignal(false)
  async function cargarRuns(pid) {
    try {
      const d = (await axios.get(`/api/projects/${encodeURIComponent(pid)}/runs`)).data
      setRuns(d?.runs || []); setRunsOk(!!d?.available)
    } catch { setRuns([]); setRunsOk(false) }
  }
  createEffect(() => {
    const id = openId()
    if (!id) return
    cargarRuns(id)
    const timer = setInterval(() => cargarRuns(id), 5000)
    onCleanup(() => clearInterval(timer))
  })
  // P62: el backend es la fuente canónica; aquí se importa lo del navegador y se sincroniza con revisión.
  const initialProjects = projects()
  syncOnStart().then(({ list, conflicts }) => {
    clearTimeout(loader);setWaiting(false)
    if (list?.length && projects() === initialProjects) setProjects(list)
    if (conflicts?.length) setConflict(t('pj.conflict'))
  })
  let staged = Promise.resolve()
  function save(list) {
    const prev = projects()
    setProjects(list); persist(list)
    staged = staged.then(async prior => {
      const byId = new Map((prior || []).map(p=>[p.id,p]))
      const base = prev.map(p=>byId.get(p.id) || p)
      const pending = list.map(p=>byId.has(p.id)?{...p,revision:byId.get(p.id).revision}:p)
      const {list:fin, conflicts}=await pushChanges(base, pending)
      if (projects() === list) {
        const next = list.map((p,i)=>fin[i]?.revision===p.revision ? p : fin[i])
        setProjects(next);persist(next)
      }
      if (conflicts.length) { setConflict(t('pj.conflict')); setUndo(null); return }
      return fin
    })
  }
  // Proyectos del modo actual: los de Chat y los de Code son distintos (como en Claude / Claude Code).
  const all = () => filterProjects(projects(), props.mode)
  const mine = () => all().filter(p=>!!p.preferences?.archived===archived())

  function create() {
    if (!projectName(name())) return
    if(editing()){
      save(projects().map(p=>p.id===editing()?{...p,name:projectName(name()),description:newDesc().trim()}:p))
      edit(null);setCreating(false);setName('');setNewDesc('');return
    }
    showArchived(false);showPower(false);setModel('');setConfig(null);setCoordOpen(false)
    const proj = { id: crypto.randomUUID(), name: projectName(name()), description: newDesc().trim().slice(0, 300), instructions: '', mode: normMode(props.mode),
                   schedule: { enabled: false, date: '', time: '', conditions: '' },
                   memory: '',
                   createdAt: new Date().toISOString(), conversationIds: [] }
    save([proj, ...projects()])
    setName(''); setNewDesc(''); setCreating(false)
    setOpenId(proj.id)   // entrar directamente al crear
    setPfiles([]); setRuns([]); setInstructions(''); setMemory('')
    setSec(null)
  }
  async function remove(id) {
    const pr = projects().find(p => p.id === id)
    if (pr && !await ask(t('uic.pj_del_confirm').replace('{f}', pr.name))) return
    save(projects().filter(p => p.id !== id))
    if (openId() === id) setOpenId(null)
  }
  const [recentsQuery,setRecentsQuery] = createSignal('')
  const [searchOpen,setSearchOpen] = createSignal(false)
  function openProject(p) {
    stopDictation();setPageMenu(null);setRenaming(false);setDescEdit(false);setPfiles([]);decide(false)
    showPower(false);setModel('');setConfig(null)
    setRecentsQuery('')
    setSearchOpen(false)
    setSec(null)
    setCoordOpen(false); setDraft(''); setOpenId(p.id)
    setInstructions(p.instructions || '')
    setSchedDate(p.schedule?.date || '')
    setSchedTime(p.schedule?.time || '')
    setSchedConditions(p.schedule?.conditions || '')
    setSchedEnabled(p.schedule?.enabled || false)
    setMemory(p.memory || '')
    cargarMemoria(p)
    cargarArchivos(p.id)
  }
  // Llegada desde la barra superior («Proyecto / Chat»): se abre directamente ese proyecto
  createEffect(() => {
    const target = requestedProject()
    const id = target?.id ?? target
    if (!id) return
    const p = projects().find(x => x.id === id)
    requestProject(null)
    if (p) {
      openProject(p)
      if (target.section === 'sched') {
        setInspector(true)
        setSec('sched')
        requestAnimationFrame(() => document.querySelector('.pj-row-h[data-schedule]')?.focus())
      }
    }
  })
  // La memoria del proyecto vive en el servidor (la lee y la escribe también el agente); aquí solo se muestra y se edita.
  async function cargarMemoria(p) {
    try {
      const m = (await axios.get(`/api/projects/${p.id}/memory`)).data.memory || ''
      if (!m.trim() && (p.memory || '').trim()) { await axios.put(`/api/projects/${p.id}/memory`, { memory: p.memory }); setMemory(p.memory) }   // migra la antigua (guardada en el navegador)
      else setMemory(m)
    } catch { setMemory(p.memory || '') }
  }
  function saveInstructions() {
    const id = openId()
    save(projects().map(p => p.id === id ? {
      ...p,
      instructions: instructions(),
      schedule: { enabled: schedEnabled(), date: schedDate(), time: schedTime(), conditions: schedConditions() },
      memory: '',
    } : p))
    if (id) axios.put(`/api/projects/${id}/memory`, { memory: memory() }).catch(() => {})
  }

  // ── Archivos del proyecto (en disco, en el backend) ──────────────────────
  const [pfiles, setPfiles] = createSignal([])
  const [subiendo, setSubiendo] = createSignal('')
  const [fileErr, setFileErr] = createSignal('')

  async function cargarArchivos(pid) {
    setCargandoArchivos(true); setFileErr('')
    try { setPfiles((await axios.get(`/api/projects/${pid}/files`)).data.files || []) }
    catch { setPfiles([]); setFileErr(t('pj.files_error')) }
    finally { setCargandoArchivos(false) }
  }

  /** Sube archivos sueltos o una carpeta entera, conservando las subcarpetas. */
  async function subir(fileList) {
    const lista = [...(fileList || [])]
    if (!lista.length || subiendo()) return
    const pid=openId()
    setFileErr('')
    const leer = (f) => new Promise(res => {
      const r = new FileReader()
      r.onload = () => res({ path: f.webkitRelativePath || f.name,
                             content_b64: String(r.result).split(',')[1] || '' })
      r.onerror = () => res(null)
      r.readAsDataURL(f)
    })
    try {
      for (let i = 0; i < lista.length; i += 20) {
        setSubiendo(`${Math.min(i + 20, lista.length)} / ${lista.length}`)
        const lote = []
        for (const f of (await Promise.all(lista.slice(i,i+20).map(leer))).filter(Boolean)) {
          if(pid!==openId())return
          if (f.path.split('/').pop().toUpperCase()==='AGENTS.MD') {
            const {data}=await axios.post(`/api/projects/${pid}/rules-preview`,f)
            if(pid!==openId())return
            if(data.same || !await reviewRule(f.path,data.diff))continue
            f.approved_rules=data.fingerprint
          }
          lote.push(f)
        }
        if(pid!==openId())return
        if(!lote.length)continue
        const r = await axios.post(`/api/projects/${pid}/files`, { files: lote })
        if(pid!==openId())return
        if (r.data.files) setPfiles(r.data.files)
        if (r.data.errors?.length) setFileErr(r.data.errors.map(e => `${e.path}: ${e.error}`).join(' · '))
      }
    } catch (e) { if(pid===openId())setFileErr(e?.response?.data?.message || e.message) }
    finally { setSubiendo('') }
  }

  async function borrarArchivo(path) {
    try { setPfiles((await axios.delete(`/api/projects/${openId()}/files`, { params: { path } })).data.files || []) }
    catch { /* la lista se queda como estaba */ }
  }

  const current = () => projects().find(p => p.id === openId())
  const sum = () => summarize(current(), { files: pfiles(), runs: runs(), memory: memory() })
  const st = (k) => sectionState(k, sum())
  const [draft, setDraft] = createSignal('')
  const drafts = new Map()
  createEffect(() => setDraft(drafts.get(openId()) || ''))
  const updateDraft = text => {
    drafts.set(openId(), text)
    setDraft(text)
  }
  const topics = () => topicLines(draft())
  function splitTasks() {
    const pending = topics()
    if (pending.length < 2) return
    if (pending.some(line => line.length > ENTRY_MAX)) {
      setConflict('Una tarea supera el límite de ' + ENTRY_MAX + ' caracteres.')
      return
    }
    const pid = openId()
    const batch = crypto.randomUUID()
    let created = 0
    try {
      for (const line of pending) {
        projectTopic(pid, line, batch + '-' + created)
        created++
      }
    } catch (e) { setConflict(String(e.message || e)) }
    updateDraft(pending.slice(created).join('\n'))
    setProjects(load())
  }
  const [sec, setSec] = createSignal(null)
  const [pageMenu, setPageMenu] = createSignal(null)     // botón «···» de la ruta
  const [renaming, setRenaming] = createSignal(false)
  const [descEdit, setDescEdit] = createSignal(false)
  function pagePick(id) {
    const pr = current()
    setPageMenu(null)
    if (id === 'search') { setRecentsQuery(''); setSearchOpen(v => !v) }
    else if (id === 'pin') toggleProjectPin(pr.id)
    else if (id === 'rename') setRenaming(true)
    else if (id === 'coord') setCoordOpen(v => !v)
    else if (id === 'side') toggleInspector()
    else if (id === 'archive') { archive(pr.id, !pr.preferences?.archived); setOpenId(null) }
    else if (id === 'delete') remove(pr.id)
    else action(id, pr)
  }
  // Dictado en el compositor: graba, transcribe en el equipo y añade el texto al borrador.
  const { rec, dictating, stopDictation, dictate } = createDictation({ key: openId, fail: setConflict, append: s => updateDraft((draft() ? draft() + ' ' : '') + s) })
  createEffect(()=>{
    const pid=openId()
    setBudget(null)
    if(!pid||sec()!=='ctx')return
    const controller=new AbortController()
    const files=pfiles()
    const text=instructions()
    if(files)axios.post(`/api/projects/${pid}/context-preview`,{mode:'chat',client_instructions:text,estimate_window:true},{signal:controller.signal})
      .then(({data})=>{if(!controller.signal.aborted && data.budget)setBudget(data.budget)})
      .catch(()=>{})
    onCleanup(()=>controller.abort())
  })
  const toggleSec = (k) => setSec(sec() === k ? null : k)
  const recents = () => (current()?.conversationIds || []).map(id => conversations().find(c => c.id === id)).filter(c => c && (!recentsQuery() || c.title?.toLowerCase().includes(recentsQuery().trim().toLowerCase())))
    .sort((a, b) => new Date(b.updatedAt || b.createdAt || 0) - new Date(a.updatedAt || a.createdAt || 0))
  // Solo lo que está en marcha o pide algo.
  const liveRuns = () => runsOk() ? runs().filter(r => ['needs_approval', 'running', 'queued', 'error'].includes(r.status)) : []
  function startChat() {
    const txt = draft().trim(); if (!txt) return
    updateDraft(''); props.onNewChat?.(openId()); setSendRequest(config() ? { projectPrompt:txt, config:config(), model:model() } : txt)   // UI7: se envía al entrar, como en Claude
  }

  // UI7: portada de la lista: el borrador va al proyecto elegido (por defecto, el más reciente)
  function Pin(p) {
    return <button class="mac-iconbtn pj-pin" aria-pressed={pinned(p.id)} aria-label={t(pinned(p.id) ? 'art.m_unpin' : 'art.m_pin')}
      onKeyDown={e => e.stopPropagation()} onClick={e => {
        e.stopPropagation()
        toggleProjectPin(p.id)
      }}><Icon name="pin" size={15}/></button>
  }
  const shown = createMemo(() => {
    const order = sortBy()
    const rows = listProjects(mine(), q(), order === 'recent' ? 'recent' : 'name', conversations())
    if (order === 'created') rows.sort((a,b) => (Date.parse(b.createdAt || b.created) || 0) - (Date.parse(a.createdAt || a.created) || 0))
    if (order === 'type') rows.sort((a,b) => Number(!!b.schedule?.enabled) - Number(!!a.schedule?.enabled))
    else if (reverse()) rows.reverse()
    return rows
  })
  function renameTo(p, v) {
    setRenamingId(null)
    const n = projectName(v)
    if (n && n !== p.name) save(projects().map(x => x.id === p.id ? { ...x, name: n } : x))
  }
  // Nº de archivos de cada proyecto, para las tarjetas.
  createEffect(() => {
    if (openId()) return
    for (const p of mine().slice(0, 60)) {
      if (counts()[p.id] != null) continue
      setCounts(prev=>({...prev,[p.id]:-1}))
      axios.get(`/api/projects/${p.id}/files`).then((r) => setCounts({ ...counts(), [p.id]: (r.data.files || []).length })).catch(() => {})
    }
  })

  // ── Vista: dentro de un proyecto ──────────────────────────────────────────
  return (
    <Show when={!openId()} fallback={
      <div class="panel-page mac-page pj-page">
        <Show when={review()}>{req=>
          <dialog class="pj16-review" ref={el=>queueMicrotask(()=>el.isConnected&&el.showModal())} onCancel={()=>decide(false)}>
            <h3>{t('pj16.rules')} · {req().file}</h3>
            <pre>{req().diff}</pre>
            <button class="mac-btn" onClick={()=>decide(false)}>{t('btn.cancel')}</button>
            <button class="mac-btn primary" onClick={()=>decide(true)}>{t('pj16.approve')}</button>
          </dialog>
        }</Show>
        <Show when={conflict()}><div class="pj-notice" role="status"><Icon name="warning" size={14} /><span>{conflict()}</span><button class="mac-iconbtn sm" aria-label={t('common.close')} title={t('common.close')} onClick={() => setConflict('')}><Icon name="close" size={12} /></button></div></Show>
        <nav class="pj-toolbar" aria-label={t('nav.projects')}>
          <button class="back" onClick={() => setOpenId(null)}>{t('nav.projects')}</button>
          <span class="pj-slash" aria-hidden="true">/</span>
          <span class="pj-trail" aria-current="page">{current()?.name}</span>
          <button class="mac-iconbtn pj-menu" aria-label={t('art.m_more')} title={t('art.m_more')} aria-haspopup="menu" aria-expanded={!!pageMenu()}
            onClick={(e) => setPageMenu(pageMenu() ? null : e.currentTarget)}><Icon name="more" size={16}/></button>
        </nav>
        <div class="pj-grid" classList={{ 'no-inspector': !inspector() }} onKeyDown={(e) => { if (e.altKey && (e.key === 'i' || e.key === 'I' || e.code === 'KeyI')) { e.preventDefault(); toggleInspector() } }}>
          {/* Columna principal: nombre, descripción, caja para empezar una conversación y recientes */}
          <div class="pj-main">
            <Show when={renaming()} fallback={<h1 class="pj-title">{current()?.name}</h1>}>
              <input class="pj-title pj-title-edit" value={current()?.name || ''} maxLength={80} aria-label={t('art.m_rename')}
                ref={el => queueMicrotask(() => { el.focus(); el.select() })}
                onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); else if (e.key === 'Escape') { e.currentTarget.value = current()?.name || ''; e.currentTarget.blur() } }}
                onBlur={(e) => { setRenaming(false); renameTo(current(), e.currentTarget.value) }} />
            </Show>
            <Show when={descEdit()} fallback={
              <button class="pj-desc" classList={{ none: !current()?.description }} title={t('pj.edit')} onClick={() => setDescEdit(true)}>{current()?.description || t('pj.desc_ph')}</button>}>
              <textarea class="pj-desc" rows="2" maxLength={300} aria-label={t('pj.desc_ph')} placeholder={t('pj.desc_ph')} value={current()?.description || ''}
                ref={el => queueMicrotask(() => el.focus())}
                onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); e.currentTarget.blur() } }}
                onBlur={(e) => { const v = e.currentTarget.value.trim(); setDescEdit(false); if (v !== (current()?.description || '')) save(projects().map(p => p.id === openId() ? { ...p, description: v } : p)) }} />
            </Show>
            <Show when={coordOpen()}><Suspense fallback={null}><CoordinatorBoard projectId={openId()}
              onCreated={()=>setProjects(load())} onOpenApproval={()=>props.onOpenChat?.()} /></Suspense></Show>
            <ul class="pj-summary sr-only" aria-label={t('pj.summary')}>
              <li><b>{sum().conversations}</b> {t(sum().conversations === 1 ? 'pj.sum_conv_one' : 'pj.sum_convs')}</li>
              <li><b>{sum().files}</b> {t(sum().files === 1 ? 'pj.n_file_one' : 'proj.n_files')}<Show when={sum().bytes}> · {fmtSize(sum().bytes)}</Show></li>
              <li class={sum().hasInstructions ? 'ok' : 'no'}>{t(sum().hasInstructions ? 'pj.sum_instr_on' : 'pj.sum_instr_off')}</li>
              <li class={sum().hasMemory ? 'ok' : 'no'}>{t(sum().hasMemory ? 'pj.sum_mem_on' : 'pj.sum_mem_off')}</li>
              <Show when={sum().needsAttention}><li class="warn" role="status">{sum().needsAttention} {t('pj.sum_attention')}</li></Show>
            </ul>
            <div class="pj-compose">
              <textarea rows="2" value={draft()} placeholder={t('pj.compose_ph')} aria-label={t('pj.compose_ph')}
                onInput={(e) => updateDraft(e.currentTarget.value)}
                onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); startChat() } }} />
              <div class="pj-compose-bar">
                <label class="mac-iconbtn" title={t('proj.add_files')} aria-label={t('proj.add_files')}>
                  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M8 3v10M3 8h10"/></svg>
                  <input type="file" multiple style="display:none" onChange={e => { subir(e.currentTarget.files); e.currentTarget.value = '' }} />
                </label>
                <span class="cust-grow" />
                <Show when={topics().length > 1}>
                  <button class="ui-btn sm" data-testid="split-tasks" title={t17('projects.one_draft_per_task_ui')} onClick={splitTasks}>
                    {t17('projects.create_ui')} {topics().length} {t17('projects.separate_chats_ui')}
                  </button>
                </Show>
                <Show when={micAvailable()}>
                  <button class="mac-iconbtn pj-mic" classList={{ on: !!rec() }} disabled={dictating()} aria-pressed={!!rec()} aria-label={t(rec() ? 'voice.stop' : 'voice.dictate')}
                    title={t(rec() ? 'voice.stop' : 'voice.dictate')} onClick={dictate}><Icon name="mic" size={17}/></button>
                </Show>
                <button class="pj-send" disabled={!draft().trim()} onClick={startChat} aria-label={t('pj.start')} title={t('pj.start')}>
                  <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8 13V3M3.5 7.5 8 3l4.5 4.5"/></svg>
                </button>
              </div>
            </div>
            <div class="pj-meta">
              <label class="pj-pick pj-upload" title={t('proj.add_folder')}>
                <Icon name="folder" size={15}/> {t('proj.add_folder')}
                <input type="file" multiple ref={el => el.setAttribute('webkitdirectory', '')}
                  onChange={e => { subir(e.currentTarget.files); e.currentTarget.value = '' }} />
              </label>
              <span class="cust-grow" />
              <button class="pj-pick pj-model" title={t('chat.power_title')} aria-expanded={powerOpen()} onClick={()=>{
                showPower(!powerOpen())
                if(powerOpen())axios.get('/api/models/ollama').then(r=>setModels((r.data.models||[]).map(x=>x.name||x).filter(x=>!/embed|bge|nomic|minilm|e5-|rerank/i.test(x)))).catch(()=>setModels([]))
              }}><Show when={level()!=='auto'}><OrbitIcon level={level()}/></Show>{[model(), level()==='auto'?'Auto':t('cs.lvl_'+level())].filter(Boolean).join(' · ')}</button>
            </div>
            <Show when={powerOpen()}><Suspense fallback={<StateLoading inline title={t('pj.loading')}/>}>
              <Power level={level()} onChange={setConfig} forceModel={model()} setForceModel={setModel} ollamaModels={models()} onApplied={()=>showPower(false)}/>
            </Suspense></Show>
            <Show when={liveRuns().length}>
              <section class="pj-runs" data-section="runs">
                <div class="pj-sec">{t('pj.runs')}</div>
                <For each={groupRuns(liveRuns())}>{(g) => (
                  <div role="group" aria-label={t(`side.pg_${g.group}`)}>
                    <For each={g.items}>{(r) => (
                      <button class={`pj-rec pj-run ${r.status}`} onClick={() => { loadConversation(r.conversation_id); props.onOpenChat?.() }}>
                        <span class="pj-rec-t"><span class={`sp-dot-run ${r.status}`} aria-hidden="true" /> {r.title || t('pj.conv')}
                          <Show when={r.current_step_title}><span class="pj-sub"> · {r.current_step_title}</span></Show></span>
                        <span class="pj-rec-d">{t(`side.pg_${g.group}`)}<Show when={r.step_total > 0}> · {r.steps_done}/{r.step_total}</Show></span>
                      </button>
                    )}</For>
                  </div>
                )}</For>
              </section>
            </Show>
            <section class="pj-history">
            <div class="pj-sec">{t('pj.recents')}</div>
            <Show when={searchOpen()}><input class="mac-field" type="search" ref={el => queueMicrotask(() => el.focus())} aria-label={t('pj.recents')} value={recentsQuery()} onInput={e => setRecentsQuery(e.currentTarget.value)}/></Show>
            <Show when={recents().length} fallback={<StateEmpty inline title={t(recentsQuery() ? 'cust.empty_search' : 'pj.no_convs')} cause={recentsQuery() ? '' : t('pj.no_convs_hint')} />}>
              <div class="pj-recents">
                <For each={recents()}>{(c) => (
                  <button class="pj-rec" onClick={() => { loadConversation(c.id); props.onOpenChat?.() }}>
                    <span class="pj-rec-t">{c.title || t('pj.conv')}</span><span class="pj-rec-d">{shortDate(c.updatedAt || c.createdAt)}</span>
                  </button>
                )}</For>
              </div>
            </Show>
            </section>
          </div>

          {/* Columna lateral: instrucciones, contexto, memoria, programación (cada fila se despliega) */}
          <aside class="pj-side" id="pj-inspector" aria-label={t('pj.inspector')} hidden={!inspector()}>
            <div class={`pj-row${sec() === 'instr' ? ' open' : ''}`} data-section="instr" data-state={st('instr').state}>
              <button class="pj-row-h" aria-expanded={sec() === 'instr'} onClick={() => toggleSec('instr')}>
                <span class="pj-ico"><svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 3h8a2 2 0 0 1 2 2v6l-5 5H6a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2zM16 11h-4a1 1 0 0 0-1 1v4"/></svg></span>
                <span class="pj-lbl">{t('mem2.instructions')}</span><span class="pj-act">{(current()?.instructions || '').trim() ? t('pj.edit') : t('pj.add')}</span>
              </button>
              <div class="pj-fold"><div class="pj-fold-in">
                <Show when={!sum().hasInstructions}><div class="pj-empty-act">{t('pj.instr_empty')}</div></Show>
                <textarea value={instructions()} onInput={e => setInstructions(e.target.value)} onBlur={saveInstructions} placeholder={t('proj.ph_identity')} class="g-input pj-ta" />
                <SettingsFold title={t('settings.advanced')}>
                  <ProjectContext pid={openId()} text={instructions} setText={(v) => { setInstructions(v); saveInstructions() }} revision={() => current()?.revision || 1} />
                </SettingsFold>
              </div></div>
            </div>
            <div class={`pj-row${sec() === 'ctx' ? ' open' : ''}`} data-section="ctx" data-state={st('ctx').state}>
              <button class="pj-row-h" aria-expanded={sec() === 'ctx'} onClick={() => toggleSec('ctx')}>
                <span class="pj-ico"><svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7 6.5V4.5A1.5 1.5 0 0 1 8.5 3h6A1.5 1.5 0 0 1 16 4.5v8a1.5 1.5 0 0 1-1.5 1.5H13M4.5 6h6A1.5 1.5 0 0 1 12 7.5v8a1.5 1.5 0 0 1-1.5 1.5h-6A1.5 1.5 0 0 1 3 15.5v-8A1.5 1.5 0 0 1 4.5 6z"/></svg></span>
                <span class="pj-lbl">{t('pj.context')}</span><span class="pj-act">{st('ctx').count ? `${st('ctx').count} ${t(st('ctx').count === 1 ? 'pj.n_file_one' : 'proj.n_files')}` : t('pj.add')}</span>
              </button>
              <div class="pj-fold"><div class="pj-fold-in">
                <Show when={budget()}>
                  <div class="pj16-health" data-band={health()>.85?'high':health()>=.6?'mid':'low'}>
                    <label>{t('pj16.cap')} · {Math.round(health()*100)}%
                      <progress value={budget().instruction_tokens} max={budget().rag_cap_tokens}/>
                    </label>
                    {t('pmn.tokens').replace('{n}',budget().instruction_tokens)} / {budget().rag_cap_tokens}
                  </div>
                </Show>
                <div class="pj-btns">
                  <label class="mac-btn">{t('proj.add_files')}<input type="file" multiple style="display:none" onChange={e => { subir(e.currentTarget.files); e.currentTarget.value = '' }} /></label>
                  <label class="mac-btn">{t('proj.add_folder')}<input type="file" multiple style="display:none" ref={el => el && el.setAttribute('webkitdirectory', '')} onChange={e => { subir(e.currentTarget.files); e.currentTarget.value = '' }} /></label>
                  <GuideLink task="project_docs"/>
                  <Show when={subiendo()}><span class="pj-sub">{t('proj.uploading')} {subiendo()}</span></Show>
                </div>
                <Show when={fileErr()}><div class="pj-err">{fileErr()}</div></Show>
                <Show when={!cargandoArchivos()} fallback={<StateLoading inline title={t('pj.loading')} />}>
                <Show when={pfiles().length} fallback={<StateEmpty inline title={t('proj.no_files')} cause={t('pj.no_files_hint')} />}>
                  <div class="pj-files">
                    <For each={pfiles()}>{(f) => (
                      <div class="pj-file">
                        <span role="button" tabindex="0" class="pj-file-n" title={t('prev.open')} onClick={() => openPreview(f.path, openId())}
                          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openPreview(f.path, openId()) } }}>{f.path}</span>
                        <span class="pj-sub">{fmtSize(f.size)}</span>
                        <button class="mac-iconbtn sm" aria-label={t('art.delete')} title={t('art.delete')} onClick={() => borrarArchivo(f.path)}><Icon name="close" size={12} /></button>
                      </div>
                    )}</For>
                  </div>
                </Show>
                </Show>
              </div></div>
            </div>
            <div class={`pj-row${sec() === 'mem' ? ' open' : ''}`} data-section="mem" data-state={st('mem').state}>
              <button class="pj-row-h" aria-expanded={sec() === 'mem'} onClick={() => toggleSec('mem')}>
                <span class="pj-ico"><svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M7.7 3a2.4 2.4 0 0 0-2.4 2.4 2.4 2.4 0 0 0-1.5 4.2A2.6 2.6 0 0 0 5 14.3 2.4 2.4 0 0 0 10 15V5.3A2.35 2.35 0 0 0 7.7 3zM12.3 3a2.4 2.4 0 0 1 2.4 2.4 2.4 2.4 0 0 1 1.5 4.2 2.6 2.6 0 0 1-1.2 4.7A2.4 2.4 0 0 1 10 15"/></svg></span>
                <span class="pj-lbl">{t('mem2.memory')}</span><span class="pj-act">{t('pj.view')}</span>
              </button>
              <div class="pj-fold"><div class="pj-fold-in">
                <div class="pj-hint">{t('pj.mem_hint')}</div>
                <Show when={!sum().hasMemory}><div class="pj-empty-act">{t('pj.mem_empty')}</div></Show>
                <textarea value={memory()} onInput={e => setMemory(e.target.value)} onBlur={saveInstructions} placeholder={t('proj.ph_context')} class="g-input pj-ta" />
              </div></div>
            </div>
            <div class={`pj-row${sec() === 'sched' ? ' open' : ''}`} data-section="sched" data-state={st('sched').state}>
              <button class="pj-row-h" data-schedule="" aria-expanded={sec() === 'sched'} onClick={() => toggleSec('sched')}>
                <span class="pj-ico"><svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="10" cy="10" r="7"/><path d="M10 6v4l2.6 1.6"/></svg></span>
                <span class="pj-lbl">{t('pj.scheduled')}</span><span class="pj-act">{schedEnabled() ? t('pj.edit') : t('pj.add')}</span>
              </button>
              <div class="pj-fold"><div class="pj-fold-in">
                <Show when={openId()} keyed>{pid=><ProjectSchedule pid={pid} name={current()?.name} model={model()}/>}</Show>
                <label class="pj-check"><input type="checkbox" checked={schedEnabled()} onChange={e => { setSchedEnabled(e.target.checked); saveInstructions() }} />{t('pj.sched_on')}</label>
                <Show when={schedEnabled()}>
                  <div class="pj-two">
                    <input type="date" value={schedDate()} onInput={e => setSchedDate(e.target.value)} onBlur={saveInstructions} class="g-input" />
                    <input type="time" value={schedTime()} onInput={e => setSchedTime(e.target.value)} onBlur={saveInstructions} class="g-input" />
                  </div>
                  <textarea value={schedConditions()} onInput={e => setSchedConditions(e.target.value)} onBlur={saveInstructions} placeholder={t('proj.ph_schedule')} class="g-input pj-ta sm" />
                </Show>
              </div></div>
            </div>
            <div class="pj-private"><svg width="13" height="13" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="4" y="9" width="12" height="8" rx="2"/><path d="M7 9V6.5a3 3 0 0 1 6 0V9"/></svg>{t('pj.private')}</div>
          </aside>
        </div>
        <Show when={pageMenu()}>
          <ItemMenu anchor={pageMenu()} label={current()?.name} onPick={pagePick} onClose={() => setPageMenu(null)} items={[
            { id: 'search', label: t('nav.search') },
            { id: 'pin', icon: 'pin', label: t(pinned(openId()) ? 'art.m_unpin' : 'art.m_pin'), testId: 'pj-pin' },
            { id: 'rename', icon: 'rename', label: t('art.m_rename') },
            { id: 'folder', icon: 'folder', label: t('out.open_folder'), disabled: !pfiles().length },
            { id: 'coord', label: tp('pmn.coord_title'), testId: 'pj-coord', checkbox: true, checked: coordOpen() },
            { id: 'side', label: t(inspector() ? 'pj.hide_inspector' : 'pj.show_inspector') },
            { id: 'sep', sep: true },
            { id: 'archive', icon: 'archive', label: t(current()?.preferences?.archived ? 'sess.restore' : 'sess.m_archive') },
            { id: 'delete', icon: 'trash', label: t('a11y.delete'), danger: true },
          ]} />
        </Show>
      </div>
    }>
      <div class="panel-page mac-page pj-list-page pj7">
        <Show when={conflict()}><div class="pj-notice" role="status"><Icon name="warning" size={14} /><span>{conflict()}</span><button class="mac-iconbtn sm" aria-label={t('common.close')} title={t('common.close')} onClick={() => setConflict('')}><Icon name="close" size={12} /></button></div></Show>
        <header class="pj-head">
          <h1 class="pj-head-t">{t('nav.projects')}<Show when={mine().length}><span class="pj7-count">{mine().length}</span></Show></h1>
          <span class="cust-grow" />
          <Show when={archived() || all().some(p=>p.preferences?.archived)}>
            <button class="mac-btn" aria-pressed={archived()} onClick={()=>{showArchived(!archived());setQ('')}}>{t(archived()?'nav.projects':'pj.archived')}</button>
          </Show>
          <ExpandableSearch value={q()} label={t('uic.pj_search')} onChange={v=>rearrange(()=>setQ(v))} />
          <button class="mac-iconbtn pj-sort-menu" aria-label={t('art.sort')} aria-haspopup="menu" aria-expanded={!!sortAnchor()}
            title={sortLabel(sortBy())} onClick={e => setSortAnchor(sortAnchor() ? null : e.currentTarget)}>
            ⇅<Show when={sortAnchor()}>{sortLabel(sortBy())}</Show>
          </button>
          <Show when={sortAnchor()}>{anchor =>
            <ItemMenu anchor={anchor()} items={orders.map(id => ({ id, label:sortLabel(id), checked:sortBy() === id }))}
              onPick={id => changeOrder(id)} onClose={() => setSortAnchor(null)} />
          }</Show>
          <Show when={sortBy() !== 'type'}>
            <button class="mac-iconbtn pj-direction" aria-label={t('pj.order_reverse')} title={t('pj.order_reverse')}
              onClick={() => changeOrder(sortBy(), !reverse())}>{reverse() === (sortBy() === 'name') ? '↓' : '↑'}</button>
          </Show>
          <button class="mac-btn primary" onClick={() => {edit(null);setName('');setNewDesc('');setCreating(true)}}><Icon name="plus" size={14} />{t('uic.pj_new')}</button>
        </header>

        <Show when={undoId()}><div role="status" class="pj-notice">{t('pj.archived')} <button class="mac-btn" onClick={()=>archive(undoId(),false)}>{t('improve.undo')}</button></div></Show>
        <Show when={waiting() && !mine().length}><StateLoading inline title={t('pj.loading')}/></Show>
        <Show when={creating()}>
          <div class="pj-create" role="dialog" aria-label={t(editing()?'pj.edit':'ui2.create_project')}>
            <div class="mac-form-title">{t(editing()?'pj.edit':'ui2.create_project')}</div>
            <input aria-label={t('proj.ph_name')} class="mac-field" placeholder={t('proj.ph_name')} value={name()} maxLength={80}
              onInput={e => setName(e.target.value)} onKeyDown={e => { if (e.key === 'Enter') create(); else if (e.key === 'Escape') setCreating(false) }}
              ref={(el) => requestAnimationFrame(() => el.focus())} />
            <textarea class="mac-field" rows="2" aria-label={t('pj.desc_ph')} placeholder={t('pj.desc_ph')} value={newDesc()} maxLength={300} onInput={e => setNewDesc(e.target.value)} />
            <div class="mac-form-actions">
              <button class="mac-btn" onClick={() => { setCreating(false); setName(''); setNewDesc('') }}>{t('btn.cancel')}</button>
              <button class="mac-btn primary" disabled={!projectName(name())} onClick={create}>{t(editing()?'common.save':'ui2.create_enter')}</button>
            </div>
          </div>
        </Show>

        <Show when={mine().length > 0} fallback={
          <Show when={!creating()}>
            <StateEmpty icon={<Icon name="folder" size={44} stroke={1.2} />} title={t('proj.no_projects')} cause={t('proj.hint')}
              action={{ label: t('uic.pj_new'), class: 'mac-btn primary', onClick: () => {edit(null);setName('');setNewDesc('');setCreating(true)} }} />
          </Show>
        }>
          <Show when={shown().length} fallback={<StateEmpty inline title={t('cust.empty_search')} />}>
            <div class="pj-cards">
              <For each={shown()}>
                {(p) => (
                  <div class="pj-card" tabindex="0" role="button" aria-label={p.name} onClick={() => renamingId() !== p.id && openProject(p)}
                    onKeyDown={(e) => { if (e.target===e.currentTarget && e.key === 'Enter' && renamingId() !== p.id) openProject(p) }}>
                    <div class="pj-card-top">
                      <span class="pj-card-ic"><IconFolder /></span>
                      <Show when={renamingId() === p.id} fallback={<span class="pj-card-name">{p.name}<Show when={sortBy()==='type'}> · {p.schedule?.enabled?t('pj.scheduled'):p.mode==='code'?'Code':'Chat'}</Show></span>}>
                        <input class="mac-field pj-card-rename" value={p.name} maxLength={80} aria-label={t('art.m_rename')}
                          ref={(el) => queueMicrotask(() => { el.focus(); el.select() })} onClick={(e) => e.stopPropagation()}
                          onKeyDown={(e) => { e.stopPropagation(); if (e.key === 'Enter') renameTo(p, e.currentTarget.value); else if (e.key === 'Escape') setRenamingId(null) }}
                          onBlur={(e) => renamingId() === p.id && renameTo(p, e.currentTarget.value)} />
                      </Show>
                      <Pin id={p.id}/><button class="mac-iconbtn sm pj-card-more" aria-haspopup="menu" aria-expanded={cardMenu()?.p.id === p.id} aria-label={t('art.m_more')} title={t('art.m_more')}
                        onClick={(e) => { e.stopPropagation(); setCardMenu(cardMenu()?.p.id === p.id ? null : { p, rect: e.currentTarget }) }}><Icon name="more" size={14} /></button>
                    </div>
                    <div class="pj-card-desc">{p.description || p.instructions || t('pj.desc_ph')}</div>
                    <div class="pj-card-meta">
                      <span>{t('proj.n_convs').replace('{n}', (p.conversationIds || []).length)}</span>
                      <Show when={counts()[p.id] >= 0}><span>{counts()[p.id]} {t(counts()[p.id] === 1 ? 'pj.n_file_one' : 'proj.n_files')}</span></Show>
                      <Show when={lastActivity(p, conversations())}><span>{t('uic.pj_updated').replace('{t}', ago(new Date(lastActivity(p, conversations())).toISOString()))}</span></Show>
                    </div>
                  </div>
                )}
              </For>
            </div>
          </Show>
        </Show>
        <Show when={cardMenu()}>{(m) => (
          <ItemMenu anchor={m().rect} items={[
            { id: 'open', icon: 'folder', label: t('uic.open') },
            { id: 'pin', icon: 'pin', label: t(pinned(m().p.id) ? 'hist.unpin' : 'hist.pin') },
            { id: 'rename', icon: 'rename', label: t('art.m_rename') },
            { id:'details',icon:'rename',label:t('pj.edit') },
            { id:'folder',icon:'folder',label:counts()[m().p.id]>0?t('out.open_folder'):t('ux.code.no_folder'),disabled:!(counts()[m().p.id]>0) },
            ...(coord()===false?[{id:'coord', label:t('pmn.coord.enable')}]:[]),
            { sep: true, id: 'sep' },
            { id:'archive',label:t(archived()?'sess.restore':'sess.m_archive') },
            { id: 'delete', icon: 'trash', label: t('a11y.delete'), danger: true },
          ]} onPick={(id) => { const pr = m().p; setCardMenu(null); if (id === 'pin') toggleProjectPin(pr.id); else if (id === 'open') openProject(pr); else if (id === 'rename') setRenamingId(pr.id); else if (id === 'delete') remove(pr.id); else action(id,pr) }}
            onClose={() => setCardMenu(null)} />
        )}</Show>
      </div>
    </Show>
  )
}
