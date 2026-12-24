/**
 * EnvLayout.jsx — marco común de los siete entornos (UX-011; rediseño 1.2). Las mismas cuatro zonas en todos:
 *  - arriba, una barra fina: volver · conversación · título ▾ · deshacer/rehacer … herramientas de vista del entorno · comentarios · exportar;
 *  - a la izquierda, la conversación, plegable: ilustración, frase guía, «Empezar desde un archivo» y sistema de diseño;
 *  - el lienzo de cada tipo, vacío al empezar y con cuatro muestras (EmptyStart.jsx);
 *  - abajo, UNA sola barra: las herramientas del entorno (`<Dock>`) y «Pregunta a Andromeda», que abre encima la caja para escribir.
 * Solo hay una caja para escribir a la vez: con la de abajo abierta, la conversación esconde la suya.
 * Lo que se pide se hace en el artefacto (cochatRuntime.js). Lo compartido entre tipos vive SOLO en esta carpeta.
 */
import { createSignal, createEffect, createMemo, lazy, Show, For, on, onCleanup, onMount, Suspense } from 'solid-js'
import { Portal } from 'solid-js/web'
import './entornos.css'
import { t } from '../../stores/i18n.js'
import { envSidebar, setEnvSidebar, envControls, setEnvControls } from '../../stores/artifactCreate.js'
import { formatsOf } from '../registry.js'
import { registry as commandRegistry } from '../../services/commands.js'
import { createEnvSession } from './session.js'
import { EnvContext, useEnv } from './envcontext.js'
import Composer, { DockCard, Markdown, Progress, FILE_TYPES } from './Composer.jsx'
import { IconBtn, Popover, ExportMenu } from './parts.jsx'
import EnvArt from './EnvArt.jsx'
import { emitRevision, REVISION_EVENT } from './artcollab.js'
import { activeSelection } from './selstate.js'
import { ta, fmt } from './art2Text.js'
import { stepKey, canStep, registerEnvCommands, createAreaFocus, ENV_AREAS, envMilestones } from './areas.js'
import { UndoBar, CommentsPanel, ShortcutsDialog } from './CollabPanels.jsx'
import LivePreview from './LivePreview.jsx'
import ReviewPanel from './ReviewPanel.jsx'
import { isEmpty } from './empty.js'
import { pixelWipe } from '../../services/pixelWipe.js'
import { shellOf, TITLE_MENU, cleanTitle } from '../../services/artifactshell.js'
import Icon from '../../components/Icon.jsx'
import '../../styles/art2-collab.css'
import { VISIONS, matrixValues, canPlan } from '../studio/studio.js'
import { designable } from '../studio/designmode.js'
import { isThemed } from '../slides/slidemodel.js'
import DesignBar, { createDesignMode } from '../studio/DesignBar.jsx'
import { forcedModel } from '../../stores/activeModel.js'

const StylePanel = lazy(() => import('../studio/StylePanel.jsx'))
const BlueprintPanel = lazy(() => import('../studio/BlueprintPanel.jsx'))
const QualityPanel = lazy(() => import('../studio/QualityPanel.jsx'))
const CreatePanel = lazy(() => import('../studio/CreatePanel.jsx'))
const PacksPanel = lazy(() => import('../studio/PacksPanel.jsx'))

export { IconBtn, Popover, PillSep, ZoomMenu, ExportMenu } from './parts.jsx'
export { useEnv }

/** Pinta en un hueco del marco sin salir del entorno (los eventos y el contexto siguen siendo suyos). */
const Slot = (p) => <Show when={p.at()}>{(el) => <Portal mount={el()} ref={(d) => { d.style.display = 'contents' }}>{p.children}</Portal>}</Show>
/** Herramientas del entorno en la barra de abajo. */
export const Dock = (p) => { const env = useEnv(); return <Slot at={env.dock}>{p.children}</Slot> }
/** Controles de vista (presentar, zoom, tema…) en la barra de arriba. */
export const ViewTools = (p) => { const env = useEnv(); return <Slot at={env.view}>{p.children}</Slot> }
/** Aviso breve del entorno sobre la barra de abajo. */
export function DockNote(p) {
  const env = useEnv()
  createEffect(() => env.setNote(p.text || ''))
  onCleanup(() => env.setNote(''))
  return null
}

/** Conversación del entorno: guía al empezar y, después, lo pedido y lo hecho. */
function ChatColumn(p) {
  let file, log
  const sh = () => shellOf(p.a.type)
  const msgs = () => p.s.messages()
  createEffect(() => { msgs().length; p.s.run().phase; queueMicrotask(() => { if (log) log.scrollTop = log.scrollHeight }) })
  return (
    <aside class="ax-chat" data-area="chat" aria-label={t('ux.layout.chat')}>
      <Show when={msgs().length} fallback={
        <div class="ax-chat-intro">
          <EnvArt type={p.a.type} />
          <h2 class="ax-chat-h">{p.empty ? t(`uic.hint_${p.a.type}`) : ta('gen.change_ph')}</h2>
          <Show when={p.empty}><button type="button" class="ax-card" onClick={() => file.click()}>
            <span class="ax-card-ic"><Icon name={sh().icon} size={18} /></span>
            <span><b>{t('uic.from_file')}</b><small>{ta(p.a.type === 'data' ? 'gen.from_file_data' : 'gen.from_file')}</small></span>
          </button></Show>
          <input ref={file} type="file" hidden multiple accept={FILE_TYPES} onChange={(e) => { p.s.attach(e.currentTarget.files, { open: true }); e.currentTarget.value = '' }} />
          <Show when={p.empty}><button type="button" class="ax-btn" onClick={p.onStyle}>{ta('st.style')}</button></Show>
        </div>}>
        <div ref={log} class="art2-conv" role="log" aria-label={ta('art2.chat_title')} aria-live="off">
          <For each={msgs()}>{(m) => (
            <Show when={m.role === 'assistant'} fallback={<p class="art2-msg user">{m.content}</p>}>
              <div class="art2-msg" classList={{ error: !!m.error, done: !!m.result?.changed }}>
                <Show when={m.streaming} fallback={<Markdown text={m.content} />}>
                  <Show when={p.s.run().text} fallback={<Progress run={p.s.run()} />}><Markdown text={p.s.run().text} /></Show>
                </Show>
              </div>
            </Show>
          )}</For>
        </div>
      </Show>
      <Show when={!p.asking}><Composer s={p.s} a={p.a} empty={p.empty} inChat /></Show>
    </aside>
  )
}

/** Barra superior: título con su menú, pasos y, a la derecha, lo que se ve y lo que sale. */
function TopBar(p) {
  let exportRoot
  const [editing, setEditing] = createSignal(false)
  const commit = (v) => { setEditing(false); const c = cleanTitle(v); if (c && c !== p.a.title) p.onRename?.(c) }
  const act = (id, close) => {
    close()
    if (id === 'rename') setEditing(true)
    else if (id === 'export') exportRoot?.querySelector('button')?.click()
    else ({ duplicate: p.onDuplicate, history: p.onHistory, delete: p.onDelete, review: p.onReview, keys: p.onKeys, packs: () => p.onSide('packs') })[id]?.()
  }
  const label = { rename: () => t('art.m_rename'), duplicate: () => t('art.m_dup'), export: () => t('uic.export'), history: () => t('studio.history'), delete: () => t('art.delete'),
    review: () => t('desk.inspect'), keys: () => ta('art2.shortcuts'), packs: () => ta('st.pk_title') }
  const menu = [...TITLE_MENU.slice(0, 4), 'review', 'packs', 'keys', ...TITLE_MENU.slice(4)]
  return (
    <header class="ax-top" data-area="topbar">
      <span class="ax-nav" ref={(el) => { setEnvSidebar(el); onCleanup(() => { if (envSidebar() === el) setEnvSidebar(null) }) }} />
      <button type="button" class="ax-ib ax-back" onClick={p.onClose} title={t('studio.back')} aria-label={t('studio.back')}>
        <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M20 12H4m7-7-7 7 7 7" /></svg>
      </button>
      <IconBtn icon="sidebar" tool="chat" label={p.chat ? t('ux.layout.hide_chat') : t('ux.layout.show_chat')} pressed={p.chat} onClick={p.onToggleChat} />
      <Show when={editing()} fallback={
        <Popover label={t('art.m_more')} btnClass="ax-title" button={<span class="ax-title-txt">{p.a.title}</span>}>
          {(close) => <For each={menu}>{(id) => (id === 'sep' ? <hr /> : (
            <button role="menuitem" class={id === 'delete' ? 'danger' : ''} onClick={() => act(id, close)}>{label[id]()}</button>
          ))}</For>}
        </Popover>
      }>
        <input class="ax-title-in" aria-label={t('art.m_rename')} value={p.a.title} maxLength={120}
          ref={(el) => queueMicrotask(() => { el.focus(); el.select() })}
          onKeyDown={(e) => { if (e.key === 'Enter') commit(e.currentTarget.value); else if (e.key === 'Escape') setEditing(false) }}
          onBlur={(e) => editing() && commit(e.currentTarget.value)} />
      </Show>
      <span class="ax-steps" role="group" aria-label={ta('art2.steps')}>
        <IconBtn icon="undo" tool="undo" label={ta('art2.step_undo')} disabled={!canStep(p.a, 'undo')} onClick={() => p.onStep?.('undo')} keepFocus />
        <IconBtn icon="redo" tool="redo" label={ta('art2.step_redo')} disabled={!canStep(p.a, 'redo')} onClick={() => p.onStep?.('redo')} keepFocus />
      </span>
      <span class="ax-status" role="status" aria-live="polite">{p.status}</span>
      <span class="ax-grow" />
      <span class="ax-view" ref={p.viewRef} />
      <span class="env-controls" ref={(el) => { setEnvControls(el); onCleanup(() => { if (envControls() === el) setEnvControls(null) }) }} />
      <Show when={p.design}><IconBtn icon="brush" tool="design" label={ta('st.dm')} pressed={p.design.on()} onClick={p.design.toggle} /></Show>
      <IconBtn icon="bolt" tool="create" label={ta('st.pn')} pressed={p.side === 'create'} onClick={() => p.onSide('create')} />
      <IconBtn icon="palette" tool="style" label={ta('st.style')} pressed={p.side === 'style'} onClick={() => p.onSide('style')} />
      <Show when={!p.empty}><IconBtn icon="eye" tool="quality" label={ta('st.qa')} pressed={p.side === 'qa'} onClick={() => p.onSide('qa')} /></Show>
      <IconBtn icon="comment" label={ta('art2.cm_title')} pressed={p.side === 'comments'} onClick={() => p.onSide('comments')} />
      <IconBtn icon={p.expanded ? 'shrink' : 'expand'} label={p.expanded ? t('uic.shrink') : t('uic.expand')} pressed={p.expanded} onClick={p.onToggleExpand} />
      <span class="ax-export" ref={exportRoot}><ExportMenu a={p.a} empty={p.empty} onErr={p.onErr} /></span>
    </header>
  )
}

/**
 * props: a (artefacto), layout ('editor'|'split'), status, onRename, onDuplicate, onDelete, onHistory, onClose, onStep, onProposal,
 * aside (panel bajo la barra: historial/conflicto), children (el entorno del tipo).
 */
export default function EnvLayout(p) {
  const [review, setReview] = createSignal(false)
  // En ventana estrecha el chat va encima del lienzo: abierto de entrada taparía las plantillas.
  const chatFirst = () => p.layout === 'split' && !window.matchMedia?.('(max-width: 860px)').matches
  const [chat, setChat] = createSignal(chatFirst())
  const [asking, setAsking] = createSignal(false)
  const [expanded, setExpanded] = createSignal(false)
  const [side, setSide] = createSignal('')                  // un panel lateral a la vez: style | qa | comments
  const [vision, setVision] = createSignal('')
  const [plan, setPlan] = createSignal(null)                // {ask, files}: el esquema que se está revisando antes de crear
  let planApi
  const [help, setHelp] = createSignal(false)
  const [last, setLast] = createSignal({ rev: 0, actor: null })
  const [say, setSay] = createSignal('')
  const [dock, setDock] = createSignal(null)
  const [view, setView] = createSignal(null)
  const [note, setNote] = createSignal('')
  const [answerer, setAnswerer] = createSignal(null)
  let root, askBtn, lastRev = p.a.revision
  // El marco se queda montado al pasar de un artefacto a otro: cada uno empieza con su disposición y sin nada abierto.
  const aid = createMemo(() => p.a.id)                       // cada guardado trae otro objeto: solo cuenta cambiar de artefacto
  createEffect(on(aid, () => { setChat(chatFirst()); setAsking(false); setReview(false); setSide(''); design.close(); folded = false; setVision(''); setPlan(null); setNote(''); lastRev = p.a.revision; setLast({ rev: 0, actor: null }) }, { defer: true }))
  const empty = createMemo(() => isEmpty(p.a.type, p.a.content))
  const session = createEnvSession({ art: () => p.a, propose: (ops, base) => p.onProposal?.(ops, base), answerer,
    plan: (x) => { setPlan(x); setAsking(false) } })
  const design = createDesignMode()
  const canDesign = () => designable(p.a, isThemed(p.a.content)) && !session.running() && !plan()
  createEffect(() => { if (design.on() && !canDesign()) design.close() })
  // Con un panel abierto el lienzo manda: si no caben las tres columnas, la conversación se pliega y vuelve al cerrarlo.
  let folded = false
  const toggleSide = (k) => {
    setSide(side() === k ? '' : k)
    if (side() !== 'qa') setVision('')
    if (side() && chat() && root?.clientWidth < 1500) { folded = true; setChat(false) }
    else if (!side() && folded) { folded = false; setChat(true) }
  }
  // Lo recién creado entra con el barrido de píxeles, el mismo que la tarjeta de archivo del chat. Solo al crear: en un retoque distraería.
  let main, canvas
  const reveal = () => requestAnimationFrame(() => canvas?.isConnected && pixelWipe(canvas, { host: main, key: `${aid()}:${p.a.revision}`, duration: 1100 }).catch(() => {}))
  createEffect(on(session.result, (m) => { if (m?.result?.changed && m.result.mode === 'create') reveal() }, { defer: true }))
  const env = { dock, view, setNote, empty, session, design, setAnswerer: (fn) => setAnswerer(() => fn), openAsk: () => setAsking(true) }
  const closeAsk = () => { setAsking(false); askBtn?.focus({ preventScroll: true }) }
  const onKey = (e) => {
    const s = e.defaultPrevented ? null : stepKey(e)
    if (s) { e.preventDefault(); if (canStep(p.a, s)) p.onStep?.(s); return }
    if (e.key === 'Escape' && expanded() && !e.defaultPrevented) setExpanded(false)
  }

  // ART2-026: áreas con F6 (barra superior → conversación → lienzo → barra de abajo), foco recordado y atajos desde el registro de comandos.
  const areaEl = (a) => (a === 'topbar' ? root?.querySelector('.ax-top button, .ax-top input')
    : a === 'chat' ? root?.querySelector('.ax-chat textarea') : a === 'dock' ? askBtn
      : root?.querySelector('.ax-canvas [contenteditable="true"], .ax-canvas input, .ax-canvas button, .ax-canvas'))
  const focus = createAreaFocus({ getEl: areaEl })
  const current = () => root?.contains(document.activeElement) ? document.activeElement?.closest?.('[data-area]')?.getAttribute('data-area') : null
  const cycle = (dir) => {
    const n = focus.cycle(current(), dir, ENV_AREAS.filter((a) => (a !== 'chat' || chat())))
    if (n) announce(ta('art2.area_changed', { area: ta(`art2.area_${n}`) }))
  }
  const announce = (txt) => { setSay(''); setTimeout(() => setSay(txt), 50) }
  onMount(() => {
    registerEnvCommands(commandRegistry)
    onCleanup(commandRegistry.bindHandlers({ 'env.area.next': () => cycle(1), 'env.area.prev': () => cycle(-1), 'env.shortcuts': () => setHelp(!help()) }))
  })
  const remember = (e) => { const a = e.target?.closest?.('[data-area]'); if (a) focus.remember(a.getAttribute('data-area'), e.target) }

  // ART2-007/008: el lienzo se entera de las revisiones que no ha hecho la persona por eventos.
  const onRev = (e) => {
    const d = e.detail
    if (!d || d.id !== p.a.id || d.revision <= lastRev) return
    lastRev = d.revision
    setLast({ rev: d.revision, actor: d.actor })
    for (const it of envMilestones({ revision: d.revision - 1 }, { revision: d.revision, actor: d.actor })) announce(fmt(ta(it.key), it.vars))
  }
  onMount(() => { window.addEventListener(REVISION_EVENT, onRev); onCleanup(() => window.removeEventListener(REVISION_EVENT, onRev)) })
  return (
    <EnvContext.Provider value={env}>
      <div ref={root} class={`ax-shell art-env art-env-${p.layout}`} classList={{ 'is-expanded': expanded(), 'has-chat': chat(), 'is-empty': empty(), 'is-working': session.running() }}
        data-layout={p.layout} data-type={p.a.type} onKeyDown={onKey} onFocusIn={remember}>
        <TopBar a={p.a} status={p.status} chat={chat()} expanded={expanded()} side={side()} empty={empty()} viewRef={setView} design={canDesign() && design}
          onToggleChat={() => setChat(!chat())} onSide={toggleSide} onToggleExpand={() => setExpanded(!expanded())}
          onReview={() => setReview(!review())} onKeys={() => setHelp(true)}
          onRename={p.onRename} onDuplicate={p.onDuplicate} onDelete={p.onDelete} onHistory={p.onHistory} onClose={p.onClose} onStep={p.onStep} onErr={setNote} />
        <Show when={review()}><ReviewPanel a={p.a} close={() => setReview(false)} /></Show>
        {p.aside}
        <div class="ax-body art-env-body">
          <Show when={chat()}><ChatColumn a={p.a} s={session} empty={empty()} asking={asking()} onStyle={() => toggleSide('style')} /></Show>
          <div class="ax-main" ref={main}>
            <main ref={canvas} class="ax-canvas art-env-main" data-area="canvas" tabindex="-1" aria-label={ta('art2.area_canvas')} aria-busy={session.running()} inert={!!plan()}
              style={vision() ? { filter: `url(#ax-v-${vision()})` } : undefined}>{p.children}</main>
            <Show when={session.running() && session.run().parts.length}><LivePreview type={p.a.type} run={session.run()} /></Show>
            <Show when={plan()} keyed>{(x) => <Suspense><BlueprintPanel a={p.a} plan={x} model={forcedModel} api={(o) => { planApi = o }}
              onClose={() => { if (!session.ask()) session.setAsk(x.ask); if (!session.files().length) session.setFiles(x.files); setPlan(null) }}
              onDone={(art) => { emitRevision(art, 'user'); setPlan(null); reveal() }} /></Suspense>}</Show>
            <div class="ax-dock" data-area="dock" hidden={!!plan()}>
              <Show when={note()}><p class="ax-toast" role="status">{note()}</p></Show>
              <DockCard s={session} a={p.a} formats={formatsOf(p.a.type)} onUndo={() => p.onStep?.('undo')} />
              <UndoBar a={p.a} rev={last().rev} actor={last().actor} quiet={session.running() || session.result()?.result?.changed} />
              <Show when={asking() && !design.on()}><div class="ax-askbox"><Composer s={session} a={p.a} empty={empty()} autofocus onClose={closeAsk} /></div></Show>
              <Show when={design.on()}><DesignBar a={p.a} d={design} /></Show>
              <div class="ax-bar" role="toolbar" aria-label={ta('gen.bar')} hidden={design.on()}>
                <span class="ax-bar-tools" ref={setDock} />
                <button ref={askBtn} type="button" class="ax-askbtn" title={ta('gen.ask')} aria-pressed={asking()} aria-expanded={asking()} onClick={() => setAsking(!asking())} data-testid="env-ask">
                  <Icon name="comment" size={16} /><span>{ta('gen.ask')}</span>
                </button>
              </div>
            </div>
          </div>
          <Suspense>
            <Show when={side() === 'style'}><StylePanel a={p.a} close={() => toggleSide('style')} onPick={plan() ? (x) => planApi?.setStyle(x) : undefined} /></Show>
            <Show when={side() === 'create'}><CreatePanel a={p.a} files={session.files} close={() => toggleSide('create')} /></Show>
            <Show when={side() === 'packs'}><PacksPanel close={() => toggleSide('packs')} /></Show>
            <Show when={side() === 'qa'}><QualityPanel a={p.a} vision={vision} setVision={setVision} close={() => toggleSide('qa')} /></Show>
          </Suspense>
          <Show when={side() === 'comments'}><CommentsPanel a={p.a} anchor={() => activeSelection()?.ref || null} /></Show>
        </div>
        <Show when={vision()}><svg width="0" height="0" style={{ position: 'absolute' }} aria-hidden="true"><For each={VISIONS}>{(k) => <filter id={`ax-v-${k}`} color-interpolation-filters="linearRGB"><feColorMatrix type="matrix" values={matrixValues(k)} /></filter>}</For></svg></Show>
        <Show when={help()}><ShortcutsDialog onClose={() => setHelp(false)} /></Show>
        <div class="pmn-sr-only" role="status" aria-live="polite" aria-atomic="true" data-testid="art2-live">{say()}</div>
      </div>
    </EnvContext.Provider>
  )
}

export { emitRevision }
