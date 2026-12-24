import { Portal } from 'solid-js/web'
import { envSidebar, envControls, setEnvPrivate } from '../stores/artifactCreate.js'
/**
 * TopBar.jsx — Barra superior minimalista estilo Claude Pro.
 */
import { Show, For, Suspense, createSignal, createEffect, lazy } from 'solid-js'
import { UNMOUNT_AFTER } from '../services/motion.js'
const SystemStatus = lazy(() => import('./SystemStatus.jsx'))          // 13-dic (rendimiento): solo se abre al pulsar; fuera del bundle inicial
import SysIndicator from './SysIndicator.jsx'
import { lazy as advLazy } from 'solid-js'; const AdvDiagProgress = advLazy(() => import('./advanced-diagnostics/AdvDiagProgress.jsx'))   // ADV-DIAG (diferido: fuera del bundle inicial)
import { t } from '../stores/i18n.js'
import { conversations, activeConvId, activeProject, renameConversation } from '../stores/chat.js'
import { commitTitle, MAX_TITLE } from '../services/titleEdit.js'
import { requestProject } from '../stores/projectNav.js'
import { dock, dockTabs, openDock, closeDock, refreshDockCapabilities } from '../stores/dock.js'
import { toolbarIcons } from '../services/uitools.js'
import SessionMenu from './SessionMenu.jsx'
import CodeHeaderTools from './CodeHeaderTools.jsx'   // Code: el botón que despliega el panel derecho

// Títulos por pestaña, traducidos (antes estaban fijos en español)
const ActivityHub = lazy(() => import('./ActivityHub.jsx'))
const TITLE_KEYS = {
  stats: 'nav.stats', projects: 'nav.projects', artifacts: 'nav.artifacts', models: 'settings.models', settings: 'nav.settings',
  analytics: 'nav.analytics', code: 'nav.code', lab: 'nav.lab',
}
const TITLES_PLAIN = { chat: 'Chat', chatlist: 'Chats', mcp: 'MCP Tools' }
const titleOf = (tab) => (TITLE_KEYS[tab] ? t(TITLE_KEYS[tab]) : TITLES_PLAIN[tab] || '')

const TIcon = (props) => (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{props.children}</svg>
)

export default function TopBar(props) {
  const conv = () => conversations().find(c => c.id === activeConvId())
  // Sin mensajes todavía no hay título que mostrar (es un chat nuevo)
  const chatTitle = () => (((conv()?.messages?.length ?? 0) > 0 || (conv()?.messageCount ?? 0) > 0) ? (conv().title || '') : '')
  const proj = () => activeProject()
  // UI-07: iconos de terminal / navegador / archivos solo en Code y solo de lo que existe
  createEffect(() => { if (props.activeTab() === 'code' && !dockTabs().length) refreshDockCapabilities() })
  // En Code los paneles viven dentro de Code (CodeHeaderTools); el dock flotante ya no se ofrece ahí
  const toolIcons = () => (props.activeTab() === 'code' ? [] : toolbarIcons('chat', dockTabs()))
  const toggleTool = (id) => (dock().open && dock().tab === id ? closeDock() : openDock(id))
  const [editing, setEditing] = createSignal(false)
  const [draft, setDraft] = createSignal('')
  let titleButton
  const startEdit = () => { setDraft(chatTitle()); setEditing(true) }
  function saveEdit() {
    if (!editing()) return
    setEditing(false)
    const next = commitTitle(draft(), chatTitle())
    if (next && conv()) {
      renameConversation(conv().id, next)
      queueMicrotask(() => {
        if (titleButton?.isConnected && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
          titleButton.animate?.([{ transform: 'scaleX(1)' }, { transform: 'scaleX(1.02)' }, { transform: 'scaleX(1)' }], { duration: 240, easing: 'ease-out' })
        }
      })
    }
  }
  const [showSystem, setShowSystem] = createSignal(false)
  const [sysClosing, setSysClosing] = createSignal(false)
  function closeSystem() {
    if (sysClosing()) return
    setSysClosing(true)
    setTimeout(() => { setShowSystem(false); setSysClosing(false) }, UNMOUNT_AFTER)
  }

  createEffect(() => setEnvPrivate(props.incognito()))
  const SessionControls = () => <>
      <button
        class="tb-incognito" classList={{ on: props.incognito() }} data-incognito-toggle aria-pressed={props.incognito()}
        onClick={() => props.setIncognito(v => !v)}
      >
        <Show when={!props.incognito()} fallback={<TIcon><circle cx="12" cy="12" r="4"/><path d="M12 1v3m0 16v3M1 12h3m16 0h3M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2"/></TIcon>}><TIcon><path d="M12 3a9 9 0 1 0 9 9 7 7 0 0 1-9-9z"/></TIcon></Show>
        {props.incognito() ? t('top.normal') : t('top.incognito')}
      </button>

      <SysIndicator onOpen={() => setShowSystem(true)} />
  </>
  const SidebarButton = () => (
      <button class="ui-icon-btn sidebar-toggle" aria-expanded={props.sidebarOpen()} onClick={() => props.setSidebarOpen(v => !v)}
        title={props.sidebarOpen() ? t('top.hide_sidebar') : t('top.show_sidebar')}
        aria-label={props.sidebarOpen() ? t('top.hide_sidebar') : t('top.show_sidebar')}
      >
        <TIcon><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="18" x2="21" y2="18"/></TIcon>
      </button>
  )
  return (
    <header class="topbar" style={{display: envControls() ? "none" : undefined}}  classList={{ 'topbar-code': props.activeTab() === 'code' }}>
      {/* UI-A: barra fina (--bar-h) con estilos en code2.css; antes, estilos en línea */}
      {/* Toggle sidebar */}
      <Show when={envSidebar()} keyed fallback={<SidebarButton />}>
        {host => <Portal mount={host}><SidebarButton /></Portal>}
      </Show>

      <Show when={props.activeTab() === 'chat' || props.activeTab() === 'code'} fallback={
        <div class="topbar-title">{titleOf(props.activeTab())}</div>
      }>
        {/* Título del chat; dentro de un proyecto: «Proyecto / Chat» y el proyecto lleva a su menú. En Code, sin título aún: «Nueva sesión» */}
        <Show when={!chatTitle() && props.activeTab() === 'code'}><span class="code-htitle" data-testid="code-title">{t('code2.new_session')}</span></Show>
        <Show when={chatTitle()}>
          <nav class="crumb" aria-label={t('top.crumb')}>
            <Show when={proj()}>
              <button class="crumb-proj" onClick={() => { requestProject(proj().id); props.setActiveTab?.('projects') }} title={t('top.open_project')}>{proj().name || t('hist.project')}</button>
              <span class="crumb-sep" aria-hidden="true">/</span>
            </Show>
            <Show when={editing()} fallback={
              <button class="crumb-title crumb-edit" ref={titleButton} title={chatTitle()} aria-label={`${t('top.rename_chat')}: ${chatTitle()}`} onClick={startEdit}>{chatTitle()}</button>
            }>
              <input class="crumb-input" ref={el => queueMicrotask(() => { el.focus(); el.select() })} value={draft()} maxLength={MAX_TITLE}
                aria-label={t('top.rename_chat')} onInput={e => setDraft(e.currentTarget.value)} onBlur={saveEdit}
                onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); saveEdit() } else if (e.key === 'Escape') { e.preventDefault(); setEditing(false) } }} />
            </Show>
            <SessionMenu onRename={startEdit} />
          </nav>
        </Show>
      </Show>

      <div class="topbar-gap" />
      <Show when={toolIcons().length}>
        <div class="tb-tools" role="toolbar" aria-label={t('pane.dock')}>
          <For each={toolIcons().map(x => x.id)}>{(id) => { const i = toolIcons().find(x => x.id === id); return (
            <button class="tb-tool ui-icon-btn" classList={{ on: dock().open && dock().tab === id }} data-tool={id} aria-pressed={dock().open && dock().tab === id}
              title={t(i.title)} aria-label={t(i.title)} onClick={() => toggleTool(id)}><TIcon><path d={i.d} /></TIcon></button>
          ) }}</For>
        </div>
      </Show>

      <AdvDiagProgress />{/* ADV-DIAG */}
      {/* Incógnito */}
      {/* VIS-08: sin `transition: all` propia en línea (cambiaba en .15 s mientras todo lo demás tarda .78 s): el estilo vive
          en .tb-incognito (ui12.css) y entra en la transmutación común. aria-pressed: estado legible por lectores de pantalla. */}
      <Show when={envControls()} keyed fallback={<SessionControls />}>
        {host => <Portal mount={host}><SessionControls /></Portal>}
      </Show>
      <Suspense fallback={null}><ActivityHub tab={props.activeTab()} go={props.setActiveTab} incognito={props.incognito} /></Suspense>
      <Show when={props.activeTab() === 'code'}><CodeHeaderTools /></Show>

      {/* Sistema: icono del equipo con punto de estado; el popover lleva al panel completo */}


      <Show when={showSystem()}>
        <SystemStatus onClose={closeSystem} closing={sysClosing()} />
      </Show>
    </header>
  )
}
