import { toast } from './Toaster.jsx'
import ItemMenu from './ItemMenu.jsx'
/**
 * CodePanel.jsx — Columna de «Code» (pestaña propia de la barra lateral). El agente trabaja en una carpeta que el usuario registra a
 * propósito, con un perfil de herramientas y un modo de permisos; después se ven los cambios (diff), git, terminal y MCP del proyecto.
 */
import { For, Show, Suspense, lazy, createSignal, createMemo, createEffect, on, onMount, onCleanup } from 'solid-js'
import axios from 'axios'
import { codeCfg, setCodeCfg, agentRun } from '../stores/agent.js'
import { folders, loadFolders } from '../stores/codeFolders.js'
import CodeGit from './CodeGit.jsx'
import CodeContext from './CodeContext.jsx'
import CodeLauncher from './CodeLauncher.jsx'
import CodeMcp from './CodeMcp.jsx'
import TasksPanel from './TasksPanel.jsx'
import SubagentBudget from './SubagentBudget.jsx'   // HAR-A07: presupuesto agregado de subagentes
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'
import ReviewPane from './ReviewPane.jsx'
import { scopeOf, planLines, needsConfirmForce, queueBody, redoOffer, irreversibleLines, coverageKeys } from '../services/rewind.js'
import { tp } from '../services/pmnText.js'
import { saveRedoQueue, loadRedoQueue, dropRedoQueue } from '../services/rewindQueue.js'
import { rewindConversation, redoConversation, rewindSnapshot, clearRewindTail, chatState, activeConvId, setSendRequest } from '../stores/chat.js'
import { visibleTabs, activeTab, tabKeyNav, panelWidthFor, dragWidth, keyWidth, PANE_ICON, LAUNCHER_W, fitTabs, tabWidth, addablePanes } from '../services/codeLayout.js'
import { panePinned, paneDismissed, paneTab, paneHome, goPaneHome, pickPaneTab, paneWidth, setPaneWidth, setPaneVisible, closeCodePane, openCodePane, paneMax, togglePaneMax, paneOpen, setPaneOpen, setPaneNews } from '../stores/codePane.js'
import Icon from './Icon.jsx'
const EnvironmentPane = lazy(() => import('./EnvironmentPane.jsx'))   // simuladores y máquinas virtuales (agente G)
import { listUrl, siguiente } from '../services/bgprocs.js'
const TerminalPanel = lazy(() => import('./TerminalPanel.jsx'))   // UX-002: el mismo terminal que el panel lateral
const CodeBackground = lazy(() => import('./CodeBackground.jsx'))   // HAR-A03: procesos en segundo plano del agente
const BrowserPanel = lazy(() => import('./BrowserPanel.jsx'))       // UX-001: vista previa (servidores de desarrollo)
const FilesPanel = lazy(() => import('./FilesPanel.jsx'))           // UX-001: archivos de la carpeta
const RunPanel = lazy(() => import('./RunPanel.jsx'))               // bloc «Ejecutar» (antes solo en el dock flotante)
const ThreadsPane = lazy(() => import('./ThreadsPane.jsx'))         // HILOS-CODE: hilos como los de Claude Code
import { paneLabel } from '../services/paneLabel.js'
const AgentsPane = lazy(() => import('./AgentsPane.jsx'))           // modelos por papel, vistos buenos y memoria de la carpeta
import { threadsAttention, watchThreads, threadRows } from '../stores/codeThreads.js'



const FOLD_MS = 340   // = --dock-t (styles/code-clean.css)

export default function CodePanel(props) {
  const folder = () => folders().find(f => f.id === codeCfg().folderId)
  const [msg, setMsg] = createSignal('')
  const [found, setFound] = createSignal(null)           // «Revisión» de la conversación abierta: lo de cada hilo se ve en su hilo
  const cps = () => found()?.turns || []
  const [rw, setRw] = createSignal(null)                 // CODE-07: {cp, choice, plan, conflict} diálogo «volver a este punto»
  const [redo, setRedo] = createSignal(null)              // {pre_cp, chat} lo que se puede rehacer tras un rewind (esta sesión)
  const [queued, setQueued] = createSignal(null)          // cola de rehacer leída del servidor al recargar (CODE-07)
  // Lo que ofrece «Rehacer»: lo de esta sesión o, tras recargar, la cola guardada si la conversación sigue donde se dejó
  const redoNow = createMemo(() => redo() || redoOffer(queued(), codeCfg().folderId, chatState.messages))
  // Las pestañas de lo que tiene contenido (cambios, tareas, plan…) están listas al desplegar el lateral, pero nunca lo abren solas.
  const [bg, setBg] = createSignal({ n: 0, ports: 0 })
  const visibles = createMemo(() => visibleTabs({
    folderId: codeCfg().folderId, checkpoints: cps().length, selected: found()?.open ? 'findings' : null, background: bg().n, ports: bg().ports,
    running: agentRun().status === 'running', plan: (agentRun().plan || []).length, pinned: panePinned(), dismissed: paneDismissed(),
    threads: threadsAttention() || threadRows().some(row => !row.resolved && row.parent === activeConvId() && ['working', 'queued'].includes(row.state)),
  }))
  createEffect(on(() => props.incognito?.() ? '' : codeCfg().folderId, fid => {
    const stop = watchThreads(fid)
    if (stop) onCleanup(stop)
  }))
  createEffect(() => setPaneVisible(visibles()))
  const live = createMemo(() => (paneHome() ? null : activeTab(paneTab(), visibles())))
  const current = createMemo((prev) => (paneOpen() || prev === undefined ? live() : prev))   // plegándose conserva lo que enseñaba: sin parpadeo
  const setTab = pickPaneTab
  // Plegar y desplegar: el nodo se monta plegado, se fuerza el estilo y se abre, para que la transición arranque siempre desde cero;
  // al plegar se desmonta cuando ha terminado. Interrumpirlo a medias invierte el movimiento desde donde esté (son transiciones CSS).
  let dockEl, foldTimer
  const [mounted, setMounted] = createSignal(false)
  const [shown, setShown] = createSignal(false)
  createEffect(on(paneOpen, (open) => {
    clearTimeout(foldTimer)
    if (open) {
      setMounted(true)
      queueMicrotask(() => { if (!paneOpen()) return; void dockEl?.offsetWidth; setShown(true) })
      return
    }
    if (dockEl?.contains(document.activeElement)) document.querySelector('[data-testid="code-dock-toggle"]')?.focus({ preventScroll: true })
    setShown(false)
    foldTimer = setTimeout(() => setMounted(false), FOLD_MS + 60)
  }))
  onCleanup(() => clearTimeout(foldTimer))
  // UI-A: cabecera «tipo Claude». Las pestañas nunca encogen: las que no caben van al menú de desbordamiento (fitTabs).
  const [headW, setHeadW] = createSignal(Infinity)
  let headRO
  const measure = (el) => {
    if (!el || typeof ResizeObserver === 'undefined') return
    headRO?.disconnect(); headRO = new ResizeObserver(() => setHeadW(el.clientWidth)); headRO.observe(el)
  }
  onCleanup(() => headRO?.disconnect())
  const label = paneLabel
  // libre para pestañas = cabecera − relleno (24) − resumen, «+», ampliar y cerrar (4 × 30) y márgenes; Revisión e Hilos llevan número
  const fit = createMemo(() => fitTabs(visibles(), current(), headW() - 24 - 150, (k) => tabWidth(label(k)) + ((k === 'changes' ? cps().length : k === 'threads' && threadsAttention()) ? 22 : 0)))
  const [menu, setMenu] = createSignal(null)             // 'add' | 'more' | null
  const toggleMenu = (m) => setMenu(v => (v === m ? null : m))
  let moreAnchor,addAnchor

  let tabEls = {}
  function onTabKey(e, i) {
    const n = tabKeyNav(e.key, i, fit().shown.length)
    if (n == null) return
    e.preventDefault()
    const k = fit().shown[n]; setTab(k); tabEls[k]?.focus()
  }
  // El panel nunca se sale: se limita con el ancho REAL del área de Code (la barra lateral de la app también ocupa)
  const box = () => props.containerWidth?.() || (typeof window !== 'undefined' ? window.innerWidth : Infinity)
  const width = createMemo(() => panelWidthFor(paneWidth(), box()))
  const dockWidth = () => (current() ? width() : LAUNCHER_W)
  const [dragging, setDragging] = createSignal(false)
  function startDrag(e) {
    e.preventDefault()
    const x0 = e.clientX, w0 = width()
    setDragging(true)
    const move = (ev) => setPaneWidth(dragWidth(w0, x0, ev.clientX, box(), 0))
    const up = () => { setDragging(false); window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up) }
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up)
  }
  function onSepKey(e) {
    const w = keyWidth(e.key, width(), e.shiftKey, box(), 0)
    if (w == null) return
    e.preventDefault(); setPaneWidth(w)
  }
  // Procesos en segundo plano (HAR-A03): sondeo ligero para saber si Terminal y Vista previa tienen contenido
  let bgTimer
  async function pollBg() {
    clearTimeout(bgTimer)
    const id = codeCfg().folderId
    if (!id) { setBg({ n: 0, ports: 0 }); return }
    let procs = []
    try { procs = (await axios.get(listUrl(id))).data.processes || [] } catch { procs = [] }
    const vivos = procs.filter(p => p.alive)
    setBg({ n: vivos.length, ports: vivos.filter(p => p.port).length })
    bgTimer = setTimeout(pollBg, siguiente(procs))
  }
  createEffect(on(() => codeCfg().folderId, pollBg))
  onCleanup(() => clearTimeout(bgTimer))
  async function loadCps() {
    const fid = codeCfg().folderId, conv = activeConvId()
    if (!fid || !conv) { setFound(null); return }
    let next = null
    try { next = (await axios.get(`/api/code/folders/${fid}/review`, { params: { conv } })).data } catch { /* sin datos: vacío */ }
    if (fid === codeCfg().folderId && conv === activeConvId()) setFound(next)
  }
  onMount(() => { loadFolders().catch(() => {}); loadCps() })
  // CODE-07: al abrir una conversación se lee su cola de rehacer del servidor (sobrevive a recargar y a reiniciar; incógnito solo en memoria)
  createEffect(on(activeConvId, async (id) => {
    clearRewindTail(); setRedo(null); setQueued(null)
    if (!id) return
    const q = await loadRedoQueue(id)
    if (activeConvId() === id) setQueued(q)
  }))
  createEffect(() => { if (redoNow() && !paneOpen()) setPaneNews(true) })
  // Al cambiar de carpeta se vacía la revisión y se recargan sus cambios
  createEffect(on(() => [codeCfg().folderId, activeConvId()], () => { setFound(null); loadCps() }, { defer: true }))
  // Al terminar un trabajo se recarga la lista de cambios: así aparecen solos, sin tener que abrir nada
  createEffect(on(() => agentRun().status, async (st) => {
    if (!st || st === 'running') return
    const last = cps()[0], fid = codeCfg().folderId
    await loadCps()
    // Hay cambios nuevos que revisar y el lateral está plegado: punto en el botón, sin abrir nada
    if (fid === codeCfg().folderId && cps().length && (!last || cps()[0].cp !== last.cp) && !paneOpen()) setPaneNews(true)
  }, { defer: true }))
  async function openRewind(cp) {
    setMsg('')
    const r = await axios.get(`/api/code/folders/${codeCfg().folderId}/rewind/${cp}`, { validateStatus: () => true })
    if (r.status !== 200) { setMsg(r.data?.detail || `HTTP ${r.status}`); return }
    setRw({ cp, choice: 'both', plan: r.data, conflict: false })
  }
  async function doRewind(force = false) {
    const { cp, choice } = rw(), sc = scopeOf(choice)
    let pre = null
    if (sc.code) {
      const r = await axios.post(`/api/code/folders/${codeCfg().folderId}/rewind/${cp}`, force ? { force: true } : {}, { validateStatus: () => true })
      if (needsConfirmForce({ status: r.status, data: r.data })) { setRw({ ...rw(), conflict: true }); return }
      if (r.status !== 200) { setMsg(r.data?.detail || r.data?.error || `HTTP ${r.status}`); return }
      pre = r.data.pre_cp
    }
    const chatDone = sc.chat ? rewindConversation(cp) : false
    setRedo({ pre_cp: pre, chat: chatDone })
    saveRedo(cp, pre, chatDone)
    setRw(null); toast.success(t('code.rw_done')); loadCps()
  }
  /** Guarda en el servidor lo que hace falta para rehacer aunque se recargue (en incógnito el servidor solo lo guarda en memoria). */
  async function saveRedo(cp, pre, chatDone) {
    const id = activeConvId()
    if (!id || (pre == null && !chatDone)) return
    const snap = chatDone ? rewindSnapshot() : null
    await saveRedoQueue(id, queueBody({ cp, preCp: pre, folderId: codeCfg().folderId, tail: snap?.tail || [], anchor: snap?.anchor || null, incognito: !!props.incognito?.() }))
  }
  async function doRedo() {
    const r = redoNow(), q = queued(), id = activeConvId()
    let chatSkipped = false
    if (r?.pre_cp) {
      const res = await axios.post(`/api/code/folders/${codeCfg().folderId}/checkpoints/${r.pre_cp}/restore`, {}, { validateStatus: () => true })
      if (res.status !== 200) { setMsg(res.data?.detail || res.data?.error || `HTTP ${res.status}`); return }     // p. ej. archivos editados desde entonces: no se da por rehecho
    }
    if (r?.chat) chatSkipped = !redoConversation(!redo() && q ? q : null)
    setRedo(null); setQueued(null)
    if (id) dropRedoQueue(id)
    toast.info(chatSkipped ? t('code.rw_redo_chat_skipped') : t('code.rw_redone')); loadCps()
  }
  return (
    <div class="code-dock" classList={{ open: shown(), max: paneMax() && !!current(), dragging: dragging() }} ref={dockEl} inert={!paneOpen()}
      style={{ '--dock-w': `${dockWidth()}px`, '--dock-box': `${box()}px` }}>
      <Show when={mounted()}>
        <Show when={current() && !paneMax()}><div class="code-sep" role="separator" aria-orientation="vertical" tabindex="0" aria-label={t('ux.code.resize')}
          aria-valuemin="300" aria-valuemax="760" aria-valuenow={width()} onPointerDown={startDrag} onKeyDown={onSepKey} data-testid="code-panel-sep" /></Show>
        <aside class="code-side" classList={{ max: paneMax() }} aria-label={current() ? label(current()) : t('ux.code.panels')} data-testid="code-panel">
        <Show when={current()} fallback={<CodeLauncher folderId={codeCfg().folderId} incognito={props.incognito} changes={cps().length} onPick={openCodePane} />}>
        <div class="code-body">
          <header class="code-side-head" ref={measure}>
            <button class="ui-icon-btn sm code-side-home" data-testid="code-panel-home" title={tp('pmn.ctx_home')} aria-label={tp('pmn.ctx_home')} onClick={goPaneHome}><Icon name="chevron" size={14} /></button>
            <Show when={visibles().length > 1} fallback={
              <b class="code-side-title" data-testid="code-panel-title"><Icon name={PANE_ICON[current()]} size={14} />{label(current())}</b>
            }>
              <div class="ui-tabs code-tabs" role="tablist" aria-label={t('ux.code.panels')}>
                <For each={fit().shown}>{(k, i) => (
                  <button role="tab" id={`code-tab-${k}`} aria-controls={`code-tp-${k}`} aria-selected={current() === k} tabindex={current() === k ? 0 : -1}
                    ref={(el) => { tabEls[k] = el }} class="ui-tab" classList={{ on: current() === k }} onClick={() => setTab(k)} onKeyDown={(e) => onTabKey(e, i())}
                    data-testid={`code-tab-${k}`} title={label(k)}>
                    <Icon name={PANE_ICON[k]} size={14} /><span>{label(k)}</span><Show when={k === 'changes' && cps().length}><span class="sr-only">: </span><i class="code-badge">{cps().length}</i></Show><Show when={k === 'threads' && threadsAttention()}><span class="sr-only">: </span><i class="code-badge">{threadsAttention()}</i></Show>
                  </button>
                )}</For>
              </div>
              <Show when={fit().overflow.length}>
                <div class="code-side-menu-wrap">
                  <button class="ui-icon-btn sm" aria-haspopup="menu" aria-expanded={menu() === 'more'} title={t('code2.more_panes')} aria-label={t('code2.more_panes')}
                    data-testid="code-panel-more" ref={moreAnchor} onClick={() => toggleMenu('more')}><Icon name="more" size={14} /></button>
                  <Show when={menu() === 'more'}>
                    <ItemMenu kind="code-more" anchor={moreAnchor} label={t('code2.more_panes')}
                  items={fit().overflow.map(k=>({id:k,label:label(k),testId:'code-panel-more-'+k,glyph:()=> <Icon name={PANE_ICON[k]} size={14} />}))}
                  onClose={()=>setMenu(null)} onPick={k=>{setMenu(null);setTab(k)}} />
                  </Show>
                </div>
              </Show>
            </Show>
            <div class="code-side-menu-wrap">
              <button class="ui-icon-btn sm" aria-haspopup="menu" aria-expanded={menu() === 'add'} title={t('code2.more_panes')} aria-label={t('code2.more_panes')}
                data-testid="code-panel-add" disabled={!addablePanes(visibles(), codeCfg().folderId).length} ref={addAnchor} onClick={() => toggleMenu('add')}><Icon name="plus" size={14} /></button>
              <Show when={menu() === 'add'}>
                <ItemMenu kind="code-add" anchor={addAnchor} label={t('code2.more_panes')}
                  items={addablePanes(visibles(), codeCfg().folderId).map(k=>({id:k,label:label(k),testId:'code-panel-add-'+k,glyph:()=> <Icon name={PANE_ICON[k]} size={14} />}))}
                  onClose={()=>setMenu(null)} onPick={k=>{setMenu(null);openCodePane(k)}} />
              </Show>
            </div>
            <span class="code-side-gap" />
            <button class="ui-icon-btn sm" data-testid="code-panel-expand" aria-pressed={paneMax()} title={t('code2.expand')} aria-label={t('code2.expand')}
              onClick={togglePaneMax}><Icon name={paneMax() ? 'shrink' : 'expand'} size={14} /></button>
            <button class="ui-icon-btn sm code-side-x" data-testid="code-panel-close" title={t('ux.code.close_panel')} aria-label={`${t('ux.code.close_panel')}: ${label(current())}`}
              onClick={() => props.compact?.() ? visibles().forEach(closeCodePane) : closeCodePane(current())}><Icon name="close" size={14} /></button>
          </header>
          <div class="code-tp" role="tabpanel" id={`code-tp-${current()}`} data-flush={['terminal', 'preview'].includes(current()) || undefined} aria-labelledby={visibles().length > 1 ? `code-tab-${current()}` : undefined} aria-label={visibles().length > 1 ? undefined : label(current())} tabindex="0">
          <Show when={current() === 'tasks'}><TasksPanel /></Show>
          <Show when={current() === 'git'}><CodeGit folders={folders} onFolders={loadFolders} /></Show>
          <Show when={current() === 'terminal'}><Suspense><CodeBackground folderId={codeCfg().folderId} /><TerminalPanel /></Suspense></Show>   {/* UX-002: un solo terminal (interactivo, PANE-02) */}
          <Show when={current() === 'preview'}><Suspense><BrowserPanel /></Suspense></Show>
          <Show when={current() === 'files'}><Suspense><FilesPanel /></Suspense></Show>
          <Show when={current() === 'mcp'}><CodeMcp /></Show>
          <Show when={current() === 'envs'}><div class="code-envs"><Suspense><EnvironmentPane envId={codeCfg().env || 'local'} visible={() => current() === 'envs'} onChange={(env) => setCodeCfg({ env })} /></Suspense></div></Show>
          <Show when={current() === 'run'}><Suspense><RunPanel /></Suspense></Show>
          <Show when={current() === 'threads'}><Suspense><ThreadsPane incognito={props.incognito} /></Suspense></Show>
          <Show when={current() === 'agents'}><Suspense><AgentsPane folderId={codeCfg().folderId} incognito={props.incognito} /></Suspense></Show>
          <Show when={current() === 'context'}><CodeContext /></Show>
          <Show when={current() === 'plan'}>
            <ol class="code-plan" data-testid="code-plan">
              <For each={agentRun().plan || []}>{(it) => <li data-state={it.status}>{it.text}</li>}</For>
            </ol>
          </Show>
          <Show when={current() === 'changes'}>
            <ReviewPane folderId={codeCfg().folderId} conv={activeConvId()} data={found()} onReload={loadCps} onRewind={openRewind} onSend={setSendRequest} />
          </Show>
          <Show when={rw()}>
            <div class="code-rw" role="alertdialog" aria-label={t('code.rw_open')} data-testid="rewind-dialog">
              <b>{t('code.rw_title').replace('{n}', rw().cp)}</b>
              <div role="radiogroup" aria-label={t('code.rw_what')} class="code-rw-opts">
                <For each={['code', 'chat', 'both']}>{(k) => (
                  <label><input type="radio" name="rw" checked={rw().choice === k} onChange={() => setRw({ ...rw(), choice: k })} data-testid={`rewind-${k}`} /> {t('code.rw_' + k)}</label>
                )}</For>
              </div>
              <Show when={scopeOf(rw().choice).code}>
                <ul class="code-rw-files" data-testid="rewind-plan">
                  <For each={planLines(rw().plan).restore}>{(p) => <li>{t('code.rw_restore')}: {p}</li>}</For>
                  <For each={planLines(rw().plan).remove}>{(p) => <li>{t('code.rw_remove')}: {p}</li>}</For>
                </ul>
                <p class="code-rw-note">{t('code.rw_prev')}</p>
                <Show when={irreversibleLines(rw().plan).length}>
                  <div class="code-rw-warn" role="note" data-testid="rewind-irreversible">
                    <b>{tp('pmn.rw_irr_title')}</b>
                    <ul>
                      <For each={irreversibleLines(rw().plan)}>{(i) => <li>{tp('pmn.rw_irr_' + i.kind)}{i.path ? `: ${i.path}` : ''}</li>}</For>
                    </ul>
                  </div>
                </Show>
                <details class="code-rw-scope" data-testid="rewind-scope">
                  <summary>{tp('pmn.rw_scope_title')}</summary><div class="disclosure-grid"><div>
                  <p>{tp('pmn.rw_scope_recorded')}</p>
                  <p>{tp('pmn.rw_scope_not')}: {coverageKeys(rw().plan).notReversible.map((k) => tp(k)).join(', ')}.</p>
                  <Show when={coverageKeys(rw().plan).keep}><p>{tp('pmn.rw_scope_keep').replace('{n}', coverageKeys(rw().plan).keep)}</p></Show>
                </div></div></details>
              </Show>
              <Show when={rw().conflict}><p class="code-rw-warn" data-testid="rewind-conflict">{t('code.rw_conflict').replace('{files}', planLines(rw().plan).conflicts.join(', '))}</p></Show>
              <div class="code-rev-actions">
                <button class="code-undo" onClick={() => setRw(null)}>{t('common.cancel')}</button>
                <button class="code-undo" data-testid="rewind-go" onClick={() => doRewind(rw().conflict)}>{rw().conflict ? t('code.rw_force') : t('code.rw_go')}</button>
              </div>
            </div>
          </Show>
          <Show when={redoNow()}><div class="code-note"><button class="code-undo" data-testid="rewind-redo" onClick={doRedo}>{t('code.rw_redo')}</button></div></Show>
          <Show when={msg()}><div class="code-note" role="status">{msg()}</div></Show>
          <Show when={agentRun().status === 'running'}><div class="code-note running"><span class="code-pulse" aria-hidden="true" />{t('code.running')}</div></Show>
          <SubagentBudget budget={agentRun().subBudget} />
          </div>
        </div>
        </Show>
        </aside>
      </Show>
    </div>
  )
}
