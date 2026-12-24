import ExpandableSearch from './ExpandableSearch.jsx'
import { hiddenLibraryTypes, saveHiddenLibraryTypes, libraryInfo, saveLibrary, libraryPins as pins, saveLibraryPins } from '../stores/settings.js'
import { accepts, destinations, libraryType, rekey, stableRows } from '../services/library.js'
import '../styles/library15.css'
import { toast } from './Toaster.jsx'
import { ask } from '../services/dialog.js'
import GuideLink from './GuideLink.jsx'
import { api } from '../services/artifactfw.js'
import { artifactType } from '../artifacts/registry.js'
/**
 * ArtifactsPanel.jsx — Artefactos = lo que la IA ha creado para ti en el
 * workspace (Escritorio/Andromeda): páginas web, documentos, hojas, imágenes.
 *
 * A diferencia de un explorador de archivos, aquí los artefactos se PREVISUALIZAN:
 * un HTML se ve renderizado en un iframe (no su código), las imágenes se ven,
 * el markdown/texto se lee con formato. Es el equivalente local a los artefactos
 * de Claude. Se leen del backend (en la app de escritorio localStorage no es fiable).
 */
import { StateEmpty, StateLoading } from './State'
import { filterArtifacts, readArtifactModes } from '../stores/appMode.js'
import { onMount, onCleanup, createSignal, createResource, createMemo, createEffect, For, Show, lazy, Suspense } from 'solid-js'
const ArtifactStudio = lazy(() => import('./ArtifactStudio.jsx'))
import { openPreview } from '../stores/preview.js'
import { downloadWorkspaceFile } from '../services/download.js'
import { t } from '../stores/i18n.js'
import ItemMenu, { MENU_ICONS } from './ItemMenu.jsx'
import Icon from './Icon.jsx'
import { CREATE_ENTRIES, requestCreate, pendingCreate, envOpen, artifactToOpen, setArtifactToOpen } from '../stores/artifactCreate.js'


const KIND_BY_EXT = {   // color de la etiqueta del tipo de archivo
  html: 'web', htm: 'web', css: 'web', js: 'code', json: 'code', py: 'code', xml: 'code',
  txt: 'doc', md: 'doc', docx: 'doc', pdf: 'pdf', xlsx: 'sheet', csv: 'sheet',
}
const IMG_EXTS  = ['png', 'jpg', 'jpeg', 'svg', 'webp', 'gif']
const TEXT_EXTS = ['txt', 'md', 'html', 'htm', 'css', 'js', 'jsx', 'ts', 'tsx', 'json', 'py', 'csv', 'xml',
  'yaml', 'yml', 'toml', 'ini', 'sh', 'sql', 'java', 'c', 'cpp', 'h', 'go', 'rs', 'php', 'rb', 'log']

function extOf(name) {
  const i = name.lastIndexOf('.')
  return i >= 0 ? name.slice(i + 1).toLowerCase() : ''
}
function fmtSize(bytes) {
  if (!bytes) return ''
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}
function fmtDate(mtime) {
  if (!mtime) return ''
  try { return new Date(mtime * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric' }) } catch { return '' }
}
// Familia del archivo: decide el color y el icono de la tarjeta y el filtro
const kindOf = (name) => {
  const e = extOf(name)
  if (e === 'html' || e === 'htm') return 'web'
  if (IMG_EXTS.includes(e)) return 'image'
  if (['txt', 'md', 'docx', 'pdf'].includes(e)) return 'doc'
  if (['xlsx', 'csv'].includes(e)) return 'sheet'
  return 'code'
}
const KIND_ICON = {
  web: () => <path d="M3 5.5A1.5 1.5 0 0 1 4.5 4h11A1.5 1.5 0 0 1 17 5.5v9a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 3 14.5zM3 7.5h14"/>,
  doc: () => <path d="M6 3h5.5L15 6.5V16a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1zM11.5 3v3.5H15M7.5 10h5M7.5 12.5h5"/>,
  image: () => <path d="M4 4.5h12a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1zM3 14l4-4 3 3 2.5-2.5L17 15M13 8.2h.01"/>,
  sheet: () => <path d="M4 4.5h12a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1zM3 9h14M3 12.5h14M8.5 4.5v11"/>,
  code: () => <path d="M7.5 6.5 4 10l3.5 3.5M12.5 6.5 16 10l-3.5 3.5M11 5 9 15"/>,
}
const KindSvg = (p) => <svg width={p.size || 18} height={p.size || 18} viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{KIND_ICON[p.k]()}</svg>

function rawUrl(path, download) {
  // `v` evita la caché del navegador: sin él se veía la primera versión del
  // archivo aunque se hubiera modificado después.
  return `/api/files/raw?path=${encodeURIComponent(path)}${download ? '&download=1' : ''}&v=${Date.now()}`
}

async function fetchArtifacts() {
  const r = await fetch('/api/files/list')
  if (!r.ok) return []
  const data = await r.json()
  return (data.files || [])
    .filter(f => !f.is_dir)
    .sort((a, b) => (b.modified || 0) - (a.modified || 0))
}

const dirOf = (p) => { const i = p.lastIndexOf('/'); return i >= 0 ? p.slice(0, i + 1) : '' }
const baseOf = (p) => p.slice(p.lastIndexOf('/') + 1)
const copyName = (p) => { const b = baseOf(p), i = b.lastIndexOf('.'); return dirOf(p) + (i > 0 ? `${b.slice(0, i)} copy${b.slice(i)}` : `${b} copy`) }

function Cover(props) {
  let el
  const [visible,setVisible] = createSignal(false)
  onMount(() => {
    if (!window.IntersectionObserver) return
    const observer = new IntersectionObserver(entries => {
      if (entries.some(e => e.isIntersecting)) {
        observer.disconnect()
        setVisible(true)
      }
    })
    observer.observe(el)
    onCleanup(() => observer.disconnect())
  })
  // Un recurso pendiente de portada no debe suspender la página y perder scrollTop.
  const [lines, setLines] = createSignal([])
  createEffect(() => {
    if (!visible() || !['slides','docs','design','whiteboard'].includes(props.art.type)) return
    const id = props.art.id
    if (!id) return
    let current = true
    onCleanup(() => { current = false })
    api('/'+encodeURIComponent(id)+'?cover=true')
      .then(data => { if (current) setLines(data.lines || []) })
      .catch(() => { if (current) setLines([]) })
  })
  return <span ref={el} class="lib-cover">
    <Show when={lines()?.length} fallback={<><Icon name={artifactType(props.art.type)?.icon || 'file'} size={31}/><b>{props.art.title}</b></>}>
      <span class="lib-sample"><For each={lines()}>{line => <span>{line}</span>}</For></span>
    </Show>
  </span>
}

export default function ArtifactsPanel(props) {
  const [artifacts, { refetch }] = createResource(async (_, ctx) => stableRows(ctx.value, await fetchArtifacts(), 'path'))
  const [dirs] = createResource(async () => { try { const r = await fetch('/api/files/list'); const d = await r.json(); return (d.files || []).filter(f => f.is_dir).map(f => f.path) } catch { return [] } })
  const defaults = { types: [], pinned: false, status: 'active', date: '' }
  const [options, setOptions] = createSignal(defaults)
  function change(key, value) { setOptions({ ...options(), [key]: value }) }
  const info = key => libraryInfo()[key]
  const update = (key, patch) => saveLibrary({ ...libraryInfo(), [key]: { ...info(key), ...patch } })
  function markOpen(key) {
    if (!document.body.classList.contains('incognito')) update(key, { opened: Date.now() })
  }
  function moveInfo(from, to) {
    saveLibrary(rekey(libraryInfo(), from, to))
    if (pins().includes(from)) saveLibraryPins(pins().flatMap(k => k === from ? (to ? [to] : []) : [k]))
  }
  const archive = key => update(key, { archived: !info(key)?.archived })
  const archiveText = key => t(info(key)?.archived ? 'lib15.unarchive' : 'sess.m_archive')
  const visible = (key, type) => accepts(type, info(key), pins().includes(key), options())
  const studioKey = a => '/studio/' + a.id
  function shortcuts(e, a) {
    if (e.currentTarget !== e.target || e.metaKey || e.ctrlKey || e.altKey || e.repeat) return
    const action = { p: 'pin', r: 'rename', c: 'link' }[e.key.toLowerCase()]
    if (action) { e.preventDefault(); pick(a, action) }
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(a) }
  }
  const [menu, setMenu] = createSignal(null)        // { a, rect }
  const [renaming, setRenaming] = createSignal(null) // path
  const isPinned = (a) => pins().includes(a.path)
  const togglePinned = (a) => { const n = isPinned(a) ? pins().filter(x => x !== a.path) : [...pins(), a.path]; saveLibraryPins(n) }
  const [recent, { refetch: refreshRecent }] = createResource(async (_, ctx) => stableRows(ctx.value, (await api('')).artifacts || [], 'id'))
  const [openId,setOpenId] = createSignal(null)
  const [filter, setFilter] = createSignal('all')
  const [q, setQ] = createSignal('')
  const [moving, setMoving] = createSignal(null)
  const [term, setTerm] = createSignal('')
  const targets = createMemo(() => moving() ? destinations(dirs() || [],moving().path,term(),t('art.m_root')) : [])
  const types = [...CREATE_ENTRIES,{type:'system',key:'lib16.system'},{type:'other',key:'art.f_other'}]
  const available = createMemo(() => types.filter(item => !hiddenLibraryTypes().includes(item.type)))
  function toggleType(type, show) {
    saveHiddenLibraryTypes(show ? hiddenLibraryTypes().filter(id=>id!==type) : [...hiddenLibraryTypes(),type])
    if (!show) change('types',options().types.filter(id=>id!==type))
  }
  function reset() { setOptions(defaults); setFilter('all'); setQ('') }
  function showDialog(el) { queueMicrotask(() => { if (el.isConnected) el.showModal() }) }
  function chooseDestination(id) {
    const file = moving()
    setMoving(null)
    if (file) pick(file,'move',id)
  }
  let searchBox
  onMount(() => {
    const focusSearch = e => {
      if (!envOpen() && (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'f' && !document.querySelector('[role=dialog]')) {
        e.preventDefault()
        searchBox.focus()
        searchBox.select()
      }
    }
    window.addEventListener('keydown',focusSearch)
    onCleanup(() => window.removeEventListener('keydown',focusSearch))
  })
  const [sort, setSort] = createSignal('recent')   // recent | name
  const [view, setView] = createSignal('grid')     // grid | list
  // «Crear»: una petición pendiente (de aquí o del «+» del chat) abre el estudio, que crea el artefacto y su entorno.
  createEffect(() => { if (pendingCreate()) setFilter('studio') })

  const shown = createMemo(() => {
    const s = q().trim().toLowerCase()
    let l = filterArtifacts(artifacts.latest || [], props.mode, readArtifactModes()).filter(a => {
      const k = kindOf(a.path)
      if (!visible(a.path, libraryType(a.path))) return false
      if (filter() === 'web' && k !== 'web') return false
      if (filter() === 'doc' && k !== 'doc') return false
      if (filter() === 'image' && k !== 'image') return false
      if (filter() === 'other' && (k === 'web' || k === 'doc' || k === 'image')) return false
      return !s || a.path.toLowerCase().includes(s)
    })
    if (sort() === 'name') l = [...l].sort((a, b) => a.path.localeCompare(b.path))
    const pn = pins(); l = [...l].sort((a, b) => (pn.includes(b.path) ? 1 : 0) - (pn.includes(a.path) ? 1 : 0))   // los fijados, primero (el orden previo se conserva)
    return l
  })
  const filters = () => [{ id: 'all', label: t('art.f_all') }, { id: 'web', label: t('art.f_web') }, { id: 'doc', label: t('art.f_doc') }, { id: 'image', label: t('art.f_image') }, { id: 'other', label: t('art.f_other') }, { id: 'studio', label: t('studio.tab') }]
  const saved = createMemo(() => {
    if (filter() !== 'all' || recent.error) return []
    const term = q().trim().toLowerCase()
    const rows = (recent.latest || []).filter(a => visible(studioKey(a), a.type) && a.title.toLowerCase().includes(term))
    return rows.sort((a,b) => Number(pins().includes(studioKey(b))) - Number(pins().includes(studioKey(a))) || (sort() === 'name' ? a.title.localeCompare(b.title) : 0))
  })
  let root, scrollHost, previousTop = 0
  function rememberPosition() {
    scrollHost = root
    while (scrollHost.parentElement && !/auto|scroll/.test(getComputedStyle(scrollHost).overflowY)) {
      scrollHost = scrollHost.parentElement
    }
    previousTop = scrollHost.scrollTop
  }
  function returnToLibrary() {
    setFilter('all')
    // Restore as soon as the cached grid is back. A late server response
    // must not override scrolling that happened after the editor closed.
    requestAnimationFrame(() => {
      if (scrollHost?.isConnected && filter() === 'all') scrollHost.scrollTop = previousTop
    })
    refreshRecent()
  }
  function openSaved(id) {
    rememberPosition()
    markOpen('/studio/' + id)
    setOpenId(id)
    setFilter('studio')
  }
  createEffect(() => { const id = artifactToOpen(); if (id) { setArtifactToOpen(null); openSaved(id) } })
  const fidx = () => Math.max(0, filters().findIndex(f => f.id === filter()))

  // Abre el archivo en el panel lateral compartido con el chat. Antes se usaba
  // un modal propio que mostraba el HTML en blanco (X-Frame-Options: DENY) y
  // enviaba Word y Excel a una ventana nueva, que en escritorio no hace nada.
  function open(file) { markOpen(file.path); openPreview(file.path) }

  async function remove(file, ev) {
    ev.stopPropagation()
    if (!await ask(t('art.confirm_delete').replace('{f}', file.path))) return
    try {
      const response = await fetch('/api/files/delete', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: file.path }),
      })
      if (!response.ok) return flash(t('art.m_fail'))
      moveInfo(file.path)
      refetch()
    } catch { flash(t('art.m_fail')) }
  }

  const post = async (url, body) => { try { const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }); return r.ok } catch { return false } }
  const flash = (m) => { toast.info(m) }
  async function pick(a, id, sub) {
    setMenu(null)
    if (id === 'pin') togglePinned(a)
    else if (id === 'archive') archive(a.path)
    else if (id === 'rename') setRenaming(a.path)
    else if (id === 'dup') { if (await post('/api/files/copy', { src: a.path, dst: copyName(a.path) })) { refetch(); flash(t('art.m_done')) } else flash(t('art.m_fail')) }
    else if (id === 'link') { try { await navigator.clipboard.writeText(`${location.origin}${rawUrl(a.path, false).replace(/&v=\d+$/, '')}`); flash(t('art.m_copied')) } catch { flash(t('art.m_fail')) } }
    else if (id === 'share') { const r = await downloadWorkspaceFile(a.path); if (r.saved) flash(`${t('dl.saved_to')} ${r.saved}`) }
    else if (id === 'move' && !sub) { setTerm(''); setMoving(a) }
    else if (id === 'move') { const dst = (sub === '/' ? '' : `${sub}/`) + baseOf(a.path); if (await post('/api/files/move', { src: a.path, dst })) { moveInfo(a.path, dst); refetch(); flash(t('art.m_done')) } else flash(t('art.m_fail')) }
    else if (id === 'delete') await remove(a, { stopPropagation() {} })
  }
  async function commitRename(a, value) {
    setRenaming(null)
    const v = (value || '').trim().replace(/[\\/]/g, '')
    if (!v || v === baseOf(a.path)) return
    if (await post('/api/files/move', { src: a.path, dst: dirOf(a.path) + v })) { moveInfo(a.path, dirOf(a.path) + v); refetch(); flash(t('art.m_done')) } else flash(t('art.m_fail'))
  }
  const menuItems = (a) => [
    { id: 'pin', icon: 'pin', label: isPinned(a) ? t('art.m_unpin') : t('art.m_pin'), key: 'P' },
    { id: 'archive', icon: 'archive', label: archiveText(a.path) },
    { id: 'rename', icon: 'rename', label: t('art.m_rename'), key: 'R' },
    { id: 'dup', icon: 'duplicate', label: t('art.m_dup') },
    { id: 'link', icon: 'link', label: t('art.m_link'), key: 'C' },
    { id: 'share', icon: 'share', label: t('art.m_share') },
    { id: 'move', icon: 'move', label: t('art.m_move') },
    { sep: true, id: 'sep' },
    { id: 'delete', icon: 'trash', label: t('art.delete'), danger: true },
  ]
  const Actions = (p) => (
    <div class={`art2-actions${menu()?.a.path === p.a.path || isPinned(p.a) ? ' keep' : ''}`}>
      <button class={`mac-iconbtn sm${menu()?.a.path === p.a.path ? ' on' : ''}`} aria-haspopup="menu" aria-expanded={menu()?.a.path === p.a.path} title={t('art.m_more')} aria-label={t('art.m_more')}
        onClick={(e) => { e.stopPropagation(); const r = e.currentTarget; setMenu(menu()?.a.path === p.a.path ? null : { a: p.a, rect: r }) }}>
        <svg width="15" height="15" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><circle cx="3.5" cy="8" r="1.2"/><circle cx="8" cy="8" r="1.2"/><circle cx="12.5" cy="8" r="1.2"/></svg>
      </button>
      <button class={`mac-iconbtn sm art2-pinbtn${isPinned(p.a) ? ' on' : ''}`} aria-pressed={isPinned(p.a)} title={isPinned(p.a) ? t('art.m_unpin') : t('art.m_pin')} aria-label={isPinned(p.a) ? t('art.m_unpin') : t('art.m_pin')}
        onClick={(e) => { e.stopPropagation(); togglePinned(p.a) }}>
        <svg width="15" height="15" viewBox="0 0 16 16" fill={isPinned(p.a) ? 'currentColor' : 'none'} stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{MENU_ICONS.pin()}</svg>
      </button>
    </div>
  )

  return (
    <div ref={root} class="panel-page mac-page art2-page" classList={{ 'has-env': envOpen() }}>
      <header class="lib-heading"><h1 class="cust-title">{t('lib15.title')}</h1>
        <ExpandableSearch class="art2-search" value={q()} label={t('art.search')} onChange={setQ} inputRef={el=>{searchBox=el}} />
        <button class="mac-iconbtn" onClick={() => setSort(sort() === 'recent' ? 'name' : 'recent')} title={sort() === 'recent' ? t('art.sort_recent') : t('art.sort_name')} aria-label={t('art.sort')}>
          <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M2.5 4.5h11M4.5 8h7M6.5 11.5h3"/></svg>
        </button>
        <button class="mac-iconbtn" onClick={() => setView(view() === 'grid' ? 'list' : 'grid')} title={view() === 'grid' ? t('art.view_list') : t('art.view_grid')} aria-label={t('art.view')}>
          <Show when={view() === 'grid'} fallback={<svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="2.5" width="4.5" height="4.5" rx="1"/><rect x="9" y="2.5" width="4.5" height="4.5" rx="1"/><rect x="2.5" y="9" width="4.5" height="4.5" rx="1"/><rect x="9" y="9" width="4.5" height="4.5" rx="1"/></svg>}>
            <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M2.5 4h.01M5.5 4h8M2.5 8h.01M5.5 8h8M2.5 12h.01M5.5 12h8"/></svg>
          </Show>
        </button>
        <button class="mac-iconbtn" onClick={() => { refetch(); refreshRecent() }} title={t('art.refresh')} aria-label={t('art.refresh')}>
          <svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13.2 8A5.2 5.2 0 1 1 11.7 4.3M13.4 2.2v2.6h-2.6"/></svg>
        </button>
      </header>
      <div class="cust-bar">
        <div class="mac-seg cust-seg" role="tablist" aria-label={t('art.title')} style={`--n:6;--i:${fidx()}`}>
          <span class="mac-seg-thumb" aria-hidden="true" />
          <For each={filters()}>{(f) => <button role="tab" tabindex={filter() === f.id ? 0 : -1} aria-selected={filter() === f.id} class={filter() === f.id ? 'on' : ''} onClick={() => setFilter(f.id)}>{f.label}</button>}</For>
        </div>
      </div>

      <Show when={filter() !== 'studio'}>
        <details class="lib15">
          <summary>{t('lib15.filters')} · {options().types.length || t('art.f_all')} · {options().status === 'all' ? t('art.f_all') : t('lib15.'+options().status)}
            {options().date && ' · ' + t(options().date === 'today' ? 'memf.today' : 'lib15.'+options().date)}
            {options().pinned && ' · ' + t('hist.pinned')}
          </summary><div class="disclosure-grid"><div>
          <div class="lib15-row">
            <For each={available()}>{item =>
              <label><input type="checkbox" checked={options().types.includes(item.type)}
                onChange={e => change('types',e.currentTarget.checked ? [...options().types,item.type] : options().types.filter(x => x !== item.type))} />{t(item.key)}</label>
            }</For>
          </div>
          <div class="lib15-row">
            <For each={['active','archived','all']}>{state =>
              <button class="ui-btn sm" aria-pressed={options().status === state} onClick={() => change('status',state)}>{t(state === 'all' ? 'art.f_all' : 'lib15.'+state)}</button>
            }</For>
            <label><input type="checkbox" checked={options().pinned} onChange={e => change('pinned',e.currentTarget.checked)} />{t('hist.pinned')}</label>
          </div>
          <div class="lib15-row">{t('lib15.opened')}
            <For each={['','today','week','month']}>{date =>
              <button class="ui-btn sm" aria-pressed={options().date === date} onClick={() => change('date',date)}>{t(!date ? 'art.f_all' : date === 'today' ? 'memf.today' : 'lib15.'+date)}</button>
            }</For>
            <button class="ui-btn sm" onClick={reset}>{t('lib15.reset')}</button>
          </div>
          <details class="lib16-types">
            <summary>{t('lib16.manage')}</summary><div class="disclosure-grid"><div>
            <p>{t('lib16.hint')}</p>
            <div class="lib15-row">
              <For each={types}>{item =>
                <label><input type="checkbox" checked={!hiddenLibraryTypes().includes(item.type)}
                  onChange={e=>toggleType(item.type,e.currentTarget.checked)} />{t(item.key)}</label>
              }</For>
              <GuideLink task={filter() === "studio" ? "whiteboard_flow" : "doc_versions"} />
            </div>
          </div></div></details>
        </div></div></details>
      </Show>
      <section class="art-create" aria-labelledby="art-create-h">
        <h2 id="art-create-h" class="cust-sec">{t('art.make_new')}</h2>
        <div class="art-create-grid">
          <For each={CREATE_ENTRIES}>{(e) => (
            <button class="art-create-tile" data-type={e.type} data-testid={`create-${e.type}`} onClick={() => { rememberPosition(); requestCreate(e.type, e.template, false) }}>
              <span class="art-create-ic"><Icon name={e.icon} size={36} /></span>
              <span class="art-create-txt"><b>{t(e.key)}</b><small>{t(e.key + '_d')}</small></span>
            </button>
          )}</For>
        </div>
      </section>

      <Show when={filter() !== 'studio'} fallback={<Suspense fallback={<StateLoading />}><ArtifactStudio openId={openId()} onOpened={() => setOpenId(null)} onClose={returnToLibrary} /></Suspense>}>

      <Show when={saved().length}>
        <div class={view() === 'grid' ? 'art2-grid saved' : 'saved list'}>
          <For each={saved()}>{a =>
            <div class="lib15-item">
            <button type="button" class="lib-entry" data-type={a.type} onClick={() => openSaved(a.id)}>
              <Cover art={a}/>
              <span class="lib-name">{a.title}</span>
              <small>{t(artifactType(a.type)?.labelKey || 'art.title')} · #{a.revision}</small>
            </button>
            <div class="lib15-controls">
              <button class="mac-iconbtn" aria-label={t(pins().includes(studioKey(a)) ? 'art.m_unpin' : 'art.m_pin')} aria-pressed={pins().includes(studioKey(a))} onClick={() => togglePinned({path:studioKey(a)})}><svg width="16" height="16" viewBox="0 0 16 16" stroke="currentColor" fill="none">{MENU_ICONS.pin()}</svg></button>
              <button class="mac-iconbtn" title={archiveText(studioKey(a))} aria-label={archiveText(studioKey(a))} onClick={() => archive(studioKey(a))}><svg width="16" height="16" viewBox="0 0 16 16" stroke="currentColor" fill="none">{MENU_ICONS.archive()}</svg></button>
            </div>
            </div>
          }</For>
        </div>
      </Show>
      <Show when={artifacts.latest || !artifacts.loading} fallback={<StateLoading />}>
        <Show when={shown().length > 0 || saved().length > 0} fallback={
          <StateEmpty action={options()!==defaults || q() || filter()!=='all' ? {label:t('lib15.reset'),onClick:reset} : null} icon={<KindSvg k="doc" size={44} />} title={options() !== defaults || q() || (artifacts() || []).length ? t('cust.empty_search') : t('art.empty')}
            cause={options() !== defaults || q() || (artifacts() || []).length ? '' : t('art.empty_hint')} />
        }>
          <div class={view() === 'grid' ? 'art2-grid' : 'art2-list'}>
            <For each={shown()}>
              {(a) => {
                const k = kindOf(a.path)
                return (
                  <div class="art2-card" data-k={k} data-origin="workspace" data-bytes={a.size || 0} tabindex="0" role="button" onClick={() => open(a)} onKeyDown={(e) => shortcuts(e,a)}>
                    <div class="art2-thumb">
                      <div class="art2-paper">
                        <Show when={k === 'image'} fallback={
                          <>
                            <span class="art2-ext">{(extOf(a.path) || 'file').slice(0, 4)}</span>
                            <i class="art2-ln w80" /><i class="art2-ln w60" /><i class="art2-ln w70" /><i class="art2-ln w40" />
                          </>
                        }>
                          <img src={rawUrl(a.path, false)} alt={a.path} loading="lazy" />
                        </Show>
                      </div>
                    </div>
                    <div class="art2-foot">
                      <span class="art2-kico"><KindSvg k={k} /></span>
                      <div class="art2-txt">
                        <Show when={renaming() === a.path} fallback={<div class="art2-name" title={a.path}>{a.path}</div>}>
                          <input class="art2-rename" value={baseOf(a.path)} ref={(el) => queueMicrotask(() => { el.focus(); const i = el.value.lastIndexOf('.'); el.setSelectionRange(0, i > 0 ? i : el.value.length) })}
                            onClick={(e) => e.stopPropagation()} onKeyDown={(e) => { e.stopPropagation(); if (e.key === 'Enter') commitRename(a, e.currentTarget.value); else if (e.key === 'Escape') setRenaming(null) }} onBlur={(e) => { if (renaming() === a.path) commitRename(a, e.currentTarget.value) }} />
                        </Show>
                        <div class="art2-sub" title={`${a.path} · ${a.size || 0} B`}>{t('art.modified')} {fmtDate(a.modified)}{a.size ? ` · ${fmtSize(a.size)}` : ''}</div>
                      </div>
                      <Actions a={a} />
                    </div>
                  </div>
                )
              }}
            </For>
          </div>
        </Show>
      </Show>
      </Show>
      <Show when={moving()}>
        <dialog ref={showDialog} class="lib16-move" aria-labelledby="lib16-move-title" onClose={()=>setMoving(null)}>
          <header><strong id="lib16-move-title">{t('art.m_move')} · {baseOf(moving().path)}</strong>
            <button class="mac-iconbtn" aria-label={t('common.close')} onClick={()=>setMoving(null)}>×</button></header>
          <input autofocus class="g-input" type="search" aria-label={t('lib16.search')} placeholder={t('lib16.search')}
            value={term()} onInput={e=>setTerm(e.currentTarget.value)}
            onKeyDown={e=>{if(e.key==='ArrowDown'){e.preventDefault();e.currentTarget.nextElementSibling.querySelector('button')?.focus()}}}/>
          <div class="lib16-targets" onKeyDown={e=>{
            if (e.key==='ArrowDown' || e.key==='ArrowUp') {
              e.preventDefault()
              const next = e.key==='ArrowDown' ? e.target.nextElementSibling : e.target.previousElementSibling || e.currentTarget.previousElementSibling
              next?.focus()
            }
          }}>
            <For each={targets()} fallback={<p>{t('cust.empty_search')}</p>}>{item=>
              <button onClick={()=>chooseDestination(item.id)}>{item.label}</button>
            }</For>
          </div>
        </dialog>
      </Show>
      <Show when={menu()}>{(m) => <ItemMenu anchor={m().rect} items={menuItems(m().a)} onPick={(id, sub) => pick(m().a, id, sub)} onClose={() => setMenu(null)} />}</Show>
    </div>
  )
}
