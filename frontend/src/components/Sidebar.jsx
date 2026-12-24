import { ask } from '../services/dialog.js'
import { projectPinned } from '../stores/projectPins.js'
/**
 * Sidebar.jsx — Barra lateral estilo Claude + Liquid Glass iOS 26.
 * Logo nuevo, fuente elegante, nav con "Nueva conversación" bajo Chats.
 */
import { For, Show, createSignal, createMemo, onMount, onCleanup } from 'solid-js'
import axios from 'axios'
import { advancedMode, artifactsEnabled } from '../stores/settings'
import { isPro, editionLoaded, analyticsAvailable, diagAvailable } from '../stores/edition'
import { APP_VERSION_LABEL, APP_BUILD } from '../version.js'
import { t } from '../stores/i18n.js'
import UpdateDialog from './UpdateDialog.jsx'
import { conversations, inflightIds, turns, activeConvId, loadConversation, newConversation, deleteConversation, toggleFavorite, unarchiveConversation, renameConversation, archiveConversation } from '../stores/chat.js'
import ItemMenu from './ItemMenu.jsx'
import { folders } from '../stores/codeFolders.js'
import { tp } from '../services/pmnText.js'
import './threadLibrary.css'
import { groupHistory, codeThreads, cycleThread } from '../services/history.js'
import { filterByKind, kindOf } from '../services/convKind.js'
import { appMode, setAppMode, modeHome, filterProjects } from '../stores/appMode.js'
import { openConvert } from '../stores/convert.js'
import { playSound } from '../services/sound.js'

const Icon = (props) => (
  <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" style="flex-shrink:0">
    {props.children}
  </svg>
)
const IconNew    = () => <Icon><path d="M12 5v14M5 12h14"/></Icon>
const IconProjects = () => <Icon><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></Icon>
const IconArtifacts = () => <Icon><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></Icon>
const IconSearch = () => <Icon><circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/></Icon>
const IconCustomize = () => <Icon><rect x="3" y="7.5" width="18" height="12.5" rx="2.5"/><path d="M9 7.5V6a1.5 1.5 0 0 1 1.5-1.5h3A1.5 1.5 0 0 1 15 6v1.5M3 13h18"/></Icon>
const IconMore = () => <Icon><circle cx="5.5" cy="12" r="1" fill="currentColor"/><circle cx="12" cy="12" r="1" fill="currentColor"/><circle cx="18.5" cy="12" r="1" fill="currentColor"/></Icon>
const IconStats  = () => <Icon><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></Icon>
const IconAnalytics = () => <Icon><path d="M3 3v18h18"/><path d="M19 9l-5 5-4-4-3 3"/></Icon>
const IconSettings = () => <Icon><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></Icon>

// Iconos de Chat y Code: los usan los botones del selector y la píldora que se desliza entre ellos
const ChatGlyph = () => (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M8.5 3.5a6.5 6.5 0 0 0-5.2 10.4L2.5 18l4.2-.9A6.5 6.5 0 1 0 8.5 3.5z"/><path d="M15 10.2a5 5 0 0 1 4.7 7.2l.8 3.1-3.2-.7A5 5 0 0 1 11 16"/></svg>
)
const CodeGlyph = () => (
  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="8 7 3 12 8 17"/><polyline points="16 7 21 12 16 17"/><line x1="13.5" y1="5" x2="10.5" y2="19"/></svg>
)

const readProjects = () => {
  try { return JSON.parse(localStorage.getItem('andromeda_projects') || '[]') } catch { return [] }
}
const readOpen = () => {
  try { return JSON.parse(localStorage.getItem('andromeda_sb_open') || '{}') } catch { return {} }
}
const IconPin = (p) => (
  <svg width="13" height="13" viewBox="0 0 24 24" fill={p.on ? 'currentColor' : 'none'} stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
    <path d="M12 17v5M9 3h6l-1 6 3 3H7l3-3z"/>
  </svg>
)
const Chevron = (p) => (
  <svg class={`sb-chev${p.open ? ' open' : ''}`} width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M9 6l6 6-6 6"/></svg>
)

export default function Sidebar(props) {
  const isActive = (id) => props.activeTab() === id
  const go = (id) => props.setActiveTab(id)

  // Historial agrupado (Fijados / Proyectos / Recientes). Los proyectos viven
  // en localStorage; se relee cuando cambian las conversaciones o se despliega.
  const [open, setOpen] = createSignal(readOpen())
  const toggleOpen = (k) => {
    const was = isOpen(k)
    const next = { ...open(), [k]: !was }
    setOpen(next)
    try { localStorage.setItem('andromeda_sb_open', JSON.stringify(next)) } catch { /* solo conveniencia */ }
  }
  const isOpen = (k) => open()[k] ?? (k === 'pinned' || k.startsWith('f:') || k.startsWith('s:'))
  // Los chats de Code tienen su propio historial: en la pestaña Code se listan solo ellos; en el resto, solo los normales.
  // El modo (Chat / Code) NO depende de la página: desde Code se puede abrir Proyectos o Artefactos sin volver al menú de Chat.
  const histKind = () => appMode()
  const archivedList = createMemo(() => conversations().filter(c => c.archived && !c.private && kindOf(c) === histKind()))   // CODE-09
  const [limit, setLimit] = createSignal(8)
  const list = createMemo(() => filterByKind(conversations(), histKind()))
  const live = createMemo(() => new Set(inflightIds()))
  const threads = createMemo(() => histKind() === 'code' ? codeThreads(list(), folders(), live()).sort((a, b) => !a.id - !b.id) : [])   // «Sin carpeta», al final
  const [allOf, setAllOf] = createSignal({})                // carpetas de Code cuya lista se ha ampliado
  const FOLDER_ROWS = 5
  const shownChats = (g) => (allOf()[g.id] ? g.chats : g.chats.filter((c, i) => i < FOLDER_ROWS || c.id === activeConvId() || live().has(c.id)))
  const [projectRev, refreshProjects] = createSignal(0)
  const groups = createMemo(() => {
    projectRev()
    if (histKind() === 'code') return { pinned: list().filter(c => c.favorite), projects: [], sections: [], recent: [], recentTotal: 0 }
    const history = groupHistory(list(), filterProjects(readProjects().filter(p => !p.preferences?.archived), histKind()), { recentLimit: limit() })
    // Mantener la pertenencia de los chats, aunque el proyecto no se muestre.
    return { ...history, projects: history.projects.filter(g => projectPinned(g.project.id)) }
  })
  const queued = createMemo(() => new Set(turns().filter(r => r.state === 'queued').map(r => r.id)))
  const openThread = id => { loadConversation(id); go('code') }
  onMount(() => {
    const updateProjects = () => refreshProjects(n => n + 1)
    window.addEventListener('andromeda:projects-changed', updateProjects)
    onCleanup(() => window.removeEventListener('andromeda:projects-changed', updateProjects))
    const cycle = e => {
      if (e.key !== 'Tab' || !e.ctrlKey || e.metaKey || e.altKey || !isActive('code') || e.defaultPrevented) return
      const id = cycleThread(threads().flatMap(g => g.chats.map(c => c.id)), activeConvId(), e.shiftKey)
      if (id) { e.preventDefault(); openThread(id) }
    }
    window.addEventListener('keydown', cycle)
    onCleanup(() => window.removeEventListener('keydown', cycle))
  })

  // Comprobación de actualizaciones (no bloqueante, falla en silencio)
  const [update, setUpdate] = createSignal(null)  // {latest, url, notes} | null
  const [showUpdate, setShowUpdate] = createSignal(false)
  onMount(async () => {
    try {
      const r = await axios.get('/api/updates/check')
      if (r.data?.update_available) setUpdate(r.data)
    } catch { /* carga de fondo: un fallo puntual no debe molestar al usuario */ }
  })

  const IconLab   = () => <Icon><circle cx="12" cy="12" r="1"/><circle cx="19" cy="5" r="1"/><circle cx="5" cy="19" r="1"/><line x1="12" y1="13" x2="18" y2="19"/><line x1="12" y1="13" x2="6" y2="19"/><line x1="12" y1="13" x2="19" y2="6"/></Icon>

  // La barra cambia con el modo, como en Claude: Chat lista todo; Code se queda con lo esencial y el resto bajo «Más».
  const mode = appMode
  const switchMode = (m) => { setAppMode(m); go(modeHome(m)) }
  const NEW_ITEM = () => ({ id: '__new', labelKey: mode() === 'code' ? 'nav.new_session' : 'nav.new_chat', icon: IconNew,
    action: () => { if (mode() === 'code') { newConversation(null, 'code'); go('code') } else { newConversation(null, 'chat'); go('chat') } } })
  const SEARCH_ITEM = { id: '__search', labelKey: 'nav.search', icon: IconSearch, action: () => props.openSearch?.() }
  const PROJECTS_ITEM = { id: 'projects', labelKey: 'nav.projects', icon: IconProjects, action: () => go('projects') }
  const ARTIFACTS_ITEM = () => (artifactsEnabled() ? [{ id: 'artifacts', labelKey: 'nav.artifacts', icon: IconArtifacts, action: () => go('artifacts') }] : [])
  const CUSTOMIZE_ITEM = { id: 'customize', labelKey: 'nav.customize', icon: IconCustomize, action: () => go('customize') }
  const NAV_ANALYTICS = { id: 'analytics', labelKey: 'nav.analytics', icon: IconAnalytics, action: () => go('analytics') }
  // Herramienta de desarrollo: fuera del menú en la app publicada (en Configuración → General sigue el diagnóstico local).
  const NAV_DIAG = { id: 'diagnostics', labelKey: 'nav.diagnostics', icon: IconAnalytics, action: () => go('diagnostics') }
  const NAV_SETTINGS  = { id: 'settings',  labelKey: 'nav.settings',  icon: IconSettings, action: () => props.openSettings?.() }
  const NAV_ADVANCED = [
    { id: 'lab',       labelKey: 'nav.lab',    icon: IconLab,    action: () => go('lab') },
    { id: 'stats',     labelKey: 'nav.stats',  icon: IconStats,  action: () => go('stats') },
  ]
  // Lab IA y Estadísticas/MLOps son Pro y requieren modo avanzado.
  const EXTRA = () => [
    ...(analyticsAvailable() ? [NAV_ANALYTICS] : []),
    ...(import.meta.env.DEV && diagAvailable() ? [NAV_DIAG] : []),
    ...((isPro() && advancedMode()) ? NAV_ADVANCED : []),
    NAV_SETTINGS,
  ]
  // Cada modo tiene su menú; Proyectos y Artefactos abren los DEL MODO actual. El bloc de pruebas de código es el panel «Ejecutar» del dock de Code.
  const NAV = () => mode() === 'code'
    ? [NEW_ITEM(), SEARCH_ITEM, PROJECTS_ITEM, ...ARTIFACTS_ITEM(), CUSTOMIZE_ITEM]
    : [NEW_ITEM(), SEARCH_ITEM, PROJECTS_ITEM, ...ARTIFACTS_ITEM(), CUSTOMIZE_ITEM, ...EXTRA()]
  const MORE = () => (mode() === 'code' ? [...EXTRA()] : [])
  const [moreOpen, setMoreOpen] = createSignal(false)
  // UI7: un solo botón «⋯» (y clic derecho) por conversación, en lugar de tres iconos diminutos
  const [rowMenu, setRowMenu] = createSignal(null)   // { c, rect }
  const [renaming, setRenaming] = createSignal(null)
  const rowItems = (c) => [
    { id: 'pin', icon: 'pin', label: c.favorite ? t('hist.unpin') : t('hist.pin') },
    { id: 'rename', icon: 'rename', label: t('art.m_rename') },
    { id: 'move', icon: 'move', label: kindOf(c) === 'code' ? t('conv.move_chat') : t('conv.move_code') },
    { id: 'archive', icon: 'archive', label: t('ui7.sb_archive') },
    { sep: true, id: 'sep' },
    { id: 'delete', icon: 'trash', label: t('side.delete'), danger: true },
  ]
  async function pickRow(id) {
    const c = rowMenu()?.c; setRowMenu(null)
    if (!c) return
    if (id === 'pin') { if (!c.favorite) playSound('pin'); toggleFavorite(c.id) }
    else if (id === 'rename') setRenaming(c.id)
    else if (id === 'move') openConvert(c.id)
    else if (id === 'archive') archiveConversation(c.id)
    else if (id === 'delete') { if (await ask(t('ui7.sb_del_confirm').replace('{f}', c.title || t('chl.conversation')))) deleteConversation(c.id) }
  }

  const GroupHead = (p) => (
    <button class="sb-group" aria-expanded={isOpen(p.k)} onClick={() => toggleOpen(p.k)}>
      <Chevron open={isOpen(p.k)} />
      <Show when={p.folder}><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg></Show>
      <span class="sb-group-label">{p.label}</span>
      <span class="sb-count">{p.count}</span>
    </button>
  )
  const Collapse = (p) => (
    <div class={`sb-collapse${p.open ? ' open' : ''}`} inert={!p.open}>
      <div class="sb-collapse-inner"><Show when={p.open}>{p.children}</Show></div>
    </div>
  )
  const ChatRow = (p) => (
    <Show when={p.c}>
      <div class={`sb-row${activeConvId() === p.c.id ? ' active' : ''}${p.nested ? ' nested' : ''}${rowMenu()?.c.id === p.c.id ? ' menu-open' : ''}`}
        onContextMenu={(e) => { e.preventDefault(); setRowMenu({ c: p.c, rect: { left: e.clientX, right: e.clientX, top: e.clientY, bottom: e.clientY, width: 0, height: 0 } }) }}>
        <Show when={renaming() === p.c.id}>
          <input class="sb-rename" value={p.c.title || ''} maxLength={120} aria-label={t('art.m_rename')}
            ref={(el) => requestAnimationFrame(() => { el.focus(); el.select() })}
            onKeyDown={(e) => { if (e.key === 'Enter') { renameConversation(p.c.id, e.currentTarget.value.trim() || p.c.title); setRenaming(null) } else if (e.key === 'Escape') setRenaming(null) }}
            onBlur={(e) => { if (renaming() === p.c.id) { renameConversation(p.c.id, e.currentTarget.value.trim() || p.c.title); setRenaming(null) } }} />
        </Show>
        <button hidden={renaming() === p.c.id} onClick={() => { loadConversation(p.c.id); setAppMode(kindOf(p.c)); go(kindOf(p.c) === 'code' ? 'code' : 'chat') }}
          class={`sb-chat${activeConvId() === p.c.id ? ' active' : ''}`}>
          <Show when={live().has(p.c.id)}>
            <Show when={queued().has(p.c.id)} fallback={<i class="request-dot" role="img" aria-label={t('ag.working')} title={t('ag.working')} />}>
              <i class="thread-wait" role="img" aria-label={t('chat.queued')} title={t('chat.queued')}>◷</i>
            </Show>
          </Show>
          <span title={p.c.title}>{p.c.title || t('chl.conversation')}</span>
        </button>
        <button class={`sb-act${p.c.favorite ? ' on' : ''}`} aria-pressed={!!p.c.favorite}
          title={p.c.favorite ? t('hist.unpin') : t('hist.pin')} aria-label={p.c.favorite ? t('hist.unpin') : t('hist.pin')}
          onClick={(e) => { e.stopPropagation(); if (!p.c.favorite) playSound('pin'); toggleFavorite(p.c.id) }}><IconPin on={p.c.favorite} /></button>
        <button class="sb-act sb-more-btn" aria-haspopup="menu" aria-expanded={rowMenu()?.c.id === p.c.id} title={t('art.m_more')} aria-label={t('art.m_more')} data-testid="sb-row-more"
          onClick={(e) => { e.stopPropagation(); setRowMenu(rowMenu()?.c.id === p.c.id ? null : { c: p.c, rect: e.currentTarget }) }}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5.5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="18.5" cy="12" r="1.6"/></svg></button>
      </div>
    </Show>
  )

  return (
      <aside inert={!props.open() ? true : undefined} aria-hidden={!props.open()}
        class={props.open() ? 'sidebar-anim sidebar-open' : 'sidebar-anim sidebar-closed'}
      >
        {/* Logo + nombre */}
        <div
          style="display:flex;align-items:center;gap:8px;padding:22px 14px 24px 16px"
        >
          <img src="/andromeda-logo.png" alt="Andromeda" style="width:38px;height:38px;object-fit:contain;flex-shrink:0" />
          <span style="font-family:'Playfair Display',Georgia,serif;font-size:21px;font-weight:600;color:var(--text-1);letter-spacing:0.01em;flex:1;min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">Andromeda</span>
          <div class="mode-toggle sb-mode" role="tablist" aria-label={t('mode.label')}
            data-mode={mode()}>
            {/* Píldora que se desliza entre los dos modos y lleva el icono del modo activo: a mitad de camino el icono pasa de Chat a Code (solo transform/opacity) */}
            <span class="mode-thumb" aria-hidden="true">
              <span class="mode-ico mode-ico-chat"><ChatGlyph /></span>
              <span class="mode-ico mode-ico-code"><CodeGlyph /></span>
            </span>
            <button role="tab" class={mode() === 'chat' ? 'on' : ''} tabindex={mode() === 'chat' ? 0 : -1} aria-selected={mode() === 'chat'}
              title={t('mode.chat')} aria-label={t('mode.chat')} onClick={() => switchMode('chat')}><ChatGlyph /></button>
            <button role="tab" class={mode() === 'code' ? 'on' : ''} tabindex={mode() === 'code' ? 0 : -1} aria-selected={mode() === 'code'}
              title={t('mode.code')} aria-label={t('mode.code')} onClick={() => switchMode('code')}><CodeGlyph /></button>
          </div>
          <Show when={editionLoaded() && isPro()}>
            <span style="font-size:var(--fs-micro);font-weight:800;letter-spacing:0.08em;color:#fff;background:var(--grad-primary);padding:2px 7px;border-radius:6px;text-transform:uppercase">Pro</span>
          </Show>
        </div>

        {/* Navegación */}
        <nav class="sb-navlist" data-mode={mode()} aria-label={t('nav.label')}>
          <For each={NAV()}>
            {(item, i) => (
              <button onClick={item.action} style={`--n:${i()}`}
                class={`sb-nav${(item.id[0] !== '_' && isActive(item.id)) ? ' active' : ''}`}>
                <item.icon />
                <span class="sb-nav-label">{t(item.labelKey)}</span>
              </button>
            )}
          </For>
          <Show when={mode() === 'code'}>
            <button class={`sb-nav sb-more${moreOpen() ? ' open' : ''}`} style={`--n:${NAV().length}`} aria-expanded={moreOpen()}
              onClick={() => { setMoreOpen(!moreOpen()) }}>
              <IconMore />
              <span class="sb-nav-label">{t('nav.more')}</span>
              <Chevron open={moreOpen()} />
            </button>
            <Collapse open={moreOpen()}>
              <For each={MORE()}>
                {(item) => (
                  <button onClick={item.action} class={`sb-nav sb-nav-sub${isActive(item.id) ? ' active' : ''}`}>
                    <item.icon />
                    <span class="sb-nav-label">{t(item.labelKey)}</span>
                  </button>
                )}
              </For>
            </Collapse>
          </Show>
        </nav>

        {/* Historial: Fijados · Proyectos · Recientes */}
        <div class="sb-history">
          <Show when={groups().pinned.length > 0}>
            <GroupHead k="pinned" label={t('hist.pinned')} count={groups().pinned.length} />
            <Collapse open={isOpen('pinned')}>
              <For each={groups().pinned}>{(c) => <ChatRow c={c} />}</For>
            </Collapse>
          </Show>
          <Show when={mode() === 'chat'} fallback={
            <div class="thread-tree">
              <button type="button" class="sb-history-link" classList={{ active: isActive('chatlist') }}
                aria-current={isActive('chatlist') ? 'page' : undefined} onClick={() => go('chatlist')}>
                {t('code2.sessions')}<Chevron />
              </button>
              <For each={threads()} fallback={<div class="sb-empty">{t('code2.sessions_empty')}</div>}>{g => {
                const key = 'f:' + g.id
                const name = () => g.folder?.name || (g.id ? t('code.missing') + ' · ' + g.id.slice(0,6) : tp('pmn.lib_unfiled'))
                return <section class="thread-folder">
                  <div class="thread-head">
                    <button class="thread-toggle" aria-expanded={isOpen(key)} title={g.folder?.path || name()} onClick={() => toggleOpen(key)}>
                      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
                      <span>{name()}</span>
                      <Show when={g.running && !isOpen(key)}><i class="request-dot" role="img" aria-label={t('ag.working')} title={t('ag.working')} /></Show>
                      <Chevron open={isOpen(key)} />
                    </button>
                    <Show when={g.folder && g.folder.exists !== false}>
                      <button class="thread-new" title={t('nav.new_session')} aria-label={t('nav.new_session') + ' · ' + g.folder.name}
                        onClick={() => { if (!isOpen(key)) toggleOpen(key); newConversation(null,'code',g.id); go('code') }}>
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>
                      </button>
                    </Show>
                  </div>
                  <Collapse open={isOpen(key)}>
                    <For each={shownChats(g)}>{c => <ChatRow c={c} nested />}</For>
                    <Show when={g.chats.length > shownChats(g).length}>
                      <button class="thread-rest" onClick={() => setAllOf(v => ({ ...v, [g.id]: true }))}>{t('cust.show_more').replace('{n}', g.chats.length - shownChats(g).length)}</button>
                    </Show>
                  </Collapse>
                </section>
              }}</For>
            </div>
          }>
            <For each={groups().sections}>{g => <>
              <GroupHead k={'s:' + g.name} label={g.name} count={g.chats.length} />
              <Collapse open={isOpen('s:' + g.name)}><For each={g.chats}>{c => <ChatRow c={c} nested />}</For></Collapse>
            </>}</For>
          <Show when={groups().projects.length > 0}>
            <div class="sb-section sb-section-static">{t('hist.projects')}</div>
            <For each={groups().projects}>
              {(g) => (
                <>
                  <GroupHead k={'p:' + g.project.id} label={g.project.name || t('hist.project')} count={g.chats.length} folder />
                  <Collapse open={isOpen('p:' + g.project.id)}>
                    <Show when={g.chats.length > 0} fallback={<div class="sb-empty">{t('hist.project_empty')}</div>}>
                      <For each={g.chats}>{(c) => <ChatRow c={c} nested />}</For>
                    </Show>
                  </Collapse>
                </>
              )}
            </For>
          </Show>
          <button type="button" class="sb-history-link" classList={{active:isActive('chatlist')}}
            aria-current={isActive('chatlist') ? 'page' : undefined} onClick={() => go('chatlist')}>
            {t('studio.history')}<Chevron />
          </button>
          <Show when={groups().recent.length > 0} fallback={
            <Show when={groups().pinned.length === 0 && groups().projects.length === 0 && !groups().sections.length}>
              <div class="sb-empty">{mode() === 'code' ? t('code2.sessions_empty') : t('hist.none')}</div>
            </Show>
          }>
            <For each={groups().recent}>{(c) => <ChatRow c={c} />}</For>
          </Show>
            <Show when={groups().recentTotal > limit()}>
              <button class="thread-link" onClick={() => setLimit(n => n + 12)}>{t('cust.show_more').replace('{n}',groups().recentTotal-limit())}</button>
            </Show>
          </Show>
          <Show when={archivedList().length > 0}>
            <GroupHead k="archived" label={t('sess.archived')} count={archivedList().length} />
            <Collapse open={isOpen('archived')}>
              <For each={archivedList()}>{(c) => (
                <div class="sb-row archived-row" data-testid="archived-row">
                  <span class="sb-chat"><span>{c.title || 'Conversación'}</span></span>
                  <button class="sb-act" data-testid="unarchive" title={t('sess.restore')} aria-label={t('sess.restore')} onClick={() => unarchiveConversation(c.id)}>↩</button>
                </div>
              )}</For>
            </Collapse>
          </Show>
        </div>

        <Show when={rowMenu()}>{(m) => <ItemMenu anchor={m().rect} items={rowItems(m().c)} onPick={pickRow} onClose={() => setRowMenu(null)} />}</Show>
        {/* Pie: botón de nueva versión (solo si la hay) justo encima de la línea de build */}
        <Show when={update()}>
          <button onClick={() => setShowUpdate(true)} class="up-btn"
            title={`Versión ${update().latest} disponible`}>
            <span class="anim-pulse" style="width:8px;height:8px;border-radius:50%;background:var(--blue);flex-shrink:0" />
            <div style="min-width:0;line-height:1.3">
              <div style="font-size:var(--fs-base);font-weight:700;color:var(--text-1)">{t("side.update")}</div>
              <div style="font-size:var(--fs-xs);color:var(--text-3)">v{update().latest} · {t('up.see_notes')}</div>
            </div>
          </button>
          <Show when={showUpdate()}><UpdateDialog update={update()} onClose={() => setShowUpdate(false)} /></Show>
        </Show>
        <div style="flex-shrink:0;padding:12px 18px;border-top:1px solid var(--hairline);display:flex;align-items:center;gap:8px">
          <span style="font-size:var(--fs-xs);color:var(--text-3);font-weight:600;letter-spacing:0.02em" title={`Build ${APP_BUILD}`}>Andromeda {APP_VERSION_LABEL}</span>
        </div>
      </aside>
  )
}
