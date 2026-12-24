import { requestSchedule } from '../stores/scheduleNav.js'
/**
 * CommandPalette.jsx — paleta de comandos (Ctrl/Cmd+K), estilo Spotlight de macOS (§4.14).
 * Solo ofrece acciones que existen de verdad: navegar, abrir ajustes, nueva conversación, incógnito, modo agente,
 * panel de progreso, deshacer el último turno con cambios de archivos, cambiar de modelo y los comandos «/» del backend.
 */
import { registry as commandRegistry } from '../services/commands.js'
import { formatBinding } from '../services/keymap.js'
import { tp } from '../services/pmnText.js'
import { createSignal, createMemo, createEffect, For, Show, onMount, onCleanup } from 'solid-js'
import { Portal } from 'solid-js/web'
import { t } from '../stores/i18n.js'
import { filterActions, step } from '../services/palette.js'
import { openSchedules } from './SchedulesHost.jsx'
import { newConversation, activeConvId, setPendingPrompt, conversations, loadConversation } from '../stores/chat.js'
import { requestProject } from '../stores/projectNav.js'
import { openPreview } from '../stores/preview.js'
import { kindOf } from '../services/convKind.js'
import { openConvert } from '../stores/convert.js'
import { agentMode, setAgentMode, codeCfg, setCodeCfg } from '../stores/agent.js'
import { MODES, labelKey } from '../services/permmode.js'
import { toggleSidePanel } from '../stores/sidepanel.js'
import { emit } from '../stores/events.js'
import { openCodePane } from '../stores/codePane.js'
import { supportsTools } from '../stores/modelCaps.js'
import { openImportWizard } from '../stores/importwizard.js'

export const FORCE_MODEL_EVENT = 'palette:force-model'

const isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || '')
export const MOD = isMac ? '⌘' : 'Ctrl'

import { stopEverything } from '../services/emergency.js'
import { cancelAgent } from '../stores/agent.js'

export default function CommandPalette(props) {
  const [q, setQ] = createSignal('')
  const [sel, setSel] = createSignal(0)
  const [showKeys, setShowKeys] = createSignal(false)
  const [models, setModels] = createSignal([])
  const [cmds, setCmds] = createSignal([])
  const [msg, setMsg] = createSignal('')
  const [leaving, setLeaving] = createSignal(false)
  const [tab, setTab] = createSignal('all')
  const [tasks, setTasks] = createSignal([])
  const [unavailable, setUnavailable] = createSignal(false)
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  const [arts, setArts] = createSignal([])
  const [loadedSchedules, setLoadedSchedules] = createSignal(false)
  const emptySchedule = () => tab() === 'scheduled' && !q() && loadedSchedules() && !unavailable() && !results().length
  let input, list

  async function load() {
    const get = async (u) => { try { const r = await fetch(u, { signal: controller.signal }); return r.ok ? await r.json() : {} } catch { return {} } }
    get('/api/schedules').then(data => {
      if (controller.signal.aborted) return
      setLoadedSchedules(true)
      setUnavailable(!Array.isArray(data.tasks))
      setTasks(Array.isArray(data.tasks) ? data.tasks.map(({id,title,enabled,last_status,next_run}) => ({id,title,enabled,last_status,next_run})) : [])
    })
    const [m, c] = await Promise.all([get('/api/models/ollama'), get('/api/commands')])
    setModels((m.models || []).map(x => typeof x === 'string' ? x : x?.name).filter(Boolean)); setCmds(c.commands || [])
    get('/api/files/list').then(d => setArts((d.files || []).filter(f => !f.is_dir).sort((a, b) => (b.modified || 0) - (a.modified || 0)).slice(0, 60)))
  }
  onMount(() => { load(); input?.focus(); setTimeout(() => input?.focus(), 30) })

  function close() {
    if (leaving()) return
    setLeaving(true)
    setTimeout(() => props.onClose(), 270)
  }
  const done = (fn) => () => { close(); setTimeout(fn, 30) }
  const chooseProject = done(() => props.go('projects'))

  function undoLast() {
    const conv = activeConvId()
    close()
    import('./RestoreReview.jsx').then(m=>m.review(conv))
  }

  const SETTINGS = [['general', 'settings.general'], ['models', 'settings.models'], ['memory', 'settings.memory'],
    ['capabilities', 'settings.capabilities'], ['experiments', 'settings.experiments'], ['storage', 'settings.storage'], ['privacy', 'settings.privacy'], ['appearance', 'settings.appearance']]

  const actions = createMemo(() => {
    const G = { c: t('pal.g_conv'), n: t('pal.g_nav'), s: t('pal.g_settings'), m: t('pal.g_model'), k: t('pal.g_cmds'), h: t('pal.g_help') }
    const list = [
      { id: 'new', group: G.c, label: t('pal.new_chat'), keywords: ['new chat', 'nuevo'], run: done(() => { newConversation(null, 'chat'); props.go('chat') }) },
      ...(activeConvId() ? [{ id: 'convert', group: G.c, label: kindOf(conversations().find(c => c.id === activeConvId())) === 'code' ? t('conv.move_chat') : t('conv.move_code'), keywords: ['code', 'convertir', 'mover', 'convert', 'move'], run: done(() => openConvert(activeConvId())) }] : []),
      { id: 'inc', group: G.c, label: props.incognito() ? t('pal.incognito_off') : t('pal.incognito_on'), keywords: ['incognito', 'privado'], run: done(() => props.setIncognito(!props.incognito())) },
      { id: 'agent', group: G.c, label: agentMode() ? t('pal.agent_off') : t('pal.agent_on'), keywords: ['agent', 'agente', 'plan'], run: done(() => setAgentMode(!agentMode())) },
      { id: 'import', group: G.c, label: t('imp.open'), keywords: ['importar', 'import', 'claude code', 'cursor', 'zip', 'plugins', 'skills'], run: done(() => openImportWizard()) },
      { id: 'plan', group: G.c, label: t('pal.progress'), keywords: ['/plan', 'plan', 'progress', 'progreso', 'salidas'], run: done(() => toggleSidePanel()) },
      { id: 'schedules', group: G.c, label: t('sch.title'), icon: 'clock', keywords: ['tareas programadas', 'scheduled', 'cron', 'informe diario'], run: done(() => openSchedules()) },
      { id: 'undo', group: G.c, label: t('pal.undo'), keywords: ['/restaurar', '/undo', 'deshacer', 'undo', 'revert'], disabled: props.incognito(), run: undoLast },
      ...[['chat', 'pal.t_chat'], ['chatlist', 'pal.t_history'], ['projects', 'pal.t_projects'], ['artifacts', 'pal.t_artifacts']]
        .map(([id, k]) => ({ id: 'go-' + id, group: G.n, label: t(k), keywords: ['ir', 'go', id], run: done(() => props.go(id)) })),
      { id: 'dock-run', group: G.n, label: t('pal.t_run'), keywords: ['run', 'ejecutar', 'ejecución', 'sandbox'], run: done(() => { props.go('code'); openCodePane('run') }) },   // el bloc «Ejecutar» es un panel de Code
      ...MODES.map(m => ({ id: 'perm-' + m, group: G.n, label: `${t('pal.perm_set')} ${t(labelKey(m))}`, keywords: ['permisos', 'permissions', 'modo', 'mode', m], run: done(() => setCodeCfg({ permission: m })) })),
      ...(props.analytics?.() ? [{ id: 'go-analytics', group: G.n, label: t('pal.t_analytics'), keywords: ['analytics', 'mlops'], run: done(() => props.go('analytics')) }] : []),
      ...SETTINGS.map(([id, k]) => ({ id: 'set-' + id, group: G.s, label: `${t('pal.open')} ${t(k)}`, keywords: ['ajustes', 'settings', id], run: done(() => props.openSettings(id)) })),
      ...models().map(m => ({ id: 'm-' + m, group: G.m, label: `${t('pal.use_model')} ${m}`, hint: supportsTools(m) ? t('pal.tools') : '', keywords: ['modelo', 'model', m],
        run: done(() => { emit(FORCE_MODEL_EVENT, m); props.go('chat') }) })),
      ...cmds().filter(c => c.kind === 'prompt').map(c => ({ id: 'cmd-' + c.name, group: G.k, label: `/${c.name}`, hint: c.description, keywords: c.aliases || [],
        run: done(() => { props.go('chat'); setPendingPrompt('/' + c.name + ' ') }) })),
      { id: 'keys', group: G.h, label: t('pal.shortcuts'), icon: 'bolt', keywords: ['keyboard', 'shortcuts', 'atajos', 'teclado', 'tastatur', 'raccourcis', 'dreceres', '快捷键'], run: () => setShowKeys(true) },
      // PMN-017/018: lo que el registro de comandos declara visible en la paleta (mismo id que teclado y menú nativo), con su atajo de ESTA plataforma.
      ...commandRegistry.snapshot().filter(d => d.palette && d.kind !== 'prompt' && commandRegistry.isEnabled(d.id, {})).map(d => ({
        id: 'reg-' + d.id, group: G.n, label: t(d.titleKey), hint: d.bindings[commandRegistry.platform]?.[0] ? formatBinding(d.bindings[commandRegistry.platform][0], commandRegistry.platform) : '',
        keywords: [], run: done(() => commandRegistry.execute(d.id, {}, 'palette')) })),
      { id: 'stop-all', group: G.c, label: t('pal.stop_all'), keywords: ['detener', 'stop', 'emergency', 'emergencia', 'kill'], run: done(() => { cancelAgent(); stopEverything() }) },
    ]
    return list
  })
  // Elementos buscables por tipo (el filtro de pestañas decide cuáles se ven); «Acciones» son los comandos de siempre
  const TABS = ['all', 'artifacts', 'sessions', 'code', 'projects', 'scheduled']
  const tabLabel = (k) => t('pal.tab_' + k)
  const projectsList = () => { try { return JSON.parse(localStorage.getItem('andromeda_projects') || '[]') } catch { return [] } }
  const entries = createMemo(() => {
    const G = { rec: t('pal.g_recents') }
    const out = []
    const convs = conversations().filter(c => !c.private).sort((a, b) => new Date(b.updatedAt || b.createdAt || 0) - new Date(a.updatedAt || a.createdAt || 0))
    for (const c of convs) {
      const code = kindOf(c) === 'code'
      out.push({ id: 'c-' + c.id, type: code ? 'code' : 'sessions', icon: code ? 'code' : 'chat', group: G.rec, label: c.title || t('pj.conv'), keywords: [], run: done(() => { loadConversation(c.id); props.go(code ? 'code' : 'chat') }) })
    }
    for (const p of projectsList()) {
      out.push({ id: 'p-' + p.id, type: 'projects', icon: 'project', group: G.rec, label: p.name, keywords: [], run: done(() => { requestProject(p.id); props.go('projects') }) })
      const schedule = p.schedule
      if (!schedule || !(schedule.date || schedule.time || schedule.conditions || schedule.enabled)) continue
      const hint = [schedule.enabled ? t('annual.plan') : t('pal.paused'), schedule.date, schedule.time].filter(Boolean).join(' · ')
      out.push({ id: 'plan-' + p.id, type:'scheduled', icon:'clock', group:t('pal.tab_projects'),
        label:p.name, keywords:[schedule.conditions || ''], hint,
        run: done(() => { requestProject({id:p.id,section:'sched'}); props.go('projects') }) })
    }
    for (const task of tasks()) {
      const state = !task.enabled ? 'pal.paused' : task.last_status === 'error' ? 'sch.st_error' : 'sch.enabled'
      const next = task.enabled && task.next_run ? new Date(task.next_run) : null
      const hint = next && Number.isFinite(+next) ? t(state) + ' · ' + next.toLocaleString() : t(state)
      out.push({ id:'schedule-' + task.id, type:'scheduled', icon:'clock', group:t('pal.tab_scheduled'),
        label:task.title, keywords:[hint], hint, run:done(() => { requestSchedule(task.id); openSchedules() }) })
    }
    for (const a of arts()) out.push({ id: 'a-' + a.path, type: 'artifacts', icon: 'file', group: G.rec, label: a.path, keywords: [], run: done(() => openPreview(a.path)) })
    return out
  })
  const results = createMemo(() => {
    const query = q(), tb = tab()
    const ent = filterActions(entries().filter(e => tb === 'all' || e.type === tb), query, query ? 40 : (tb === 'all' ? 6 : 30))
    // Recientes: sin consulta, los últimos de cada tipo (mezclados por la pestaña «Todo»)
    const acts = (tb === 'all') ? filterActions(actions(), query, query ? 12 : 4).map(a => ({ ...a, group: t('pal.g_actions') })) : []
    return [...ent, ...acts]
  })
  createEffect(() => { results(); setSel(0) })
  createEffect(() => { sel(); list?.querySelector('[aria-selected="true"]')?.scrollIntoView?.({ block: 'nearest' }) })

  function run(a) { setMsg(''); a?.run() }
  const ICONS = {
    chat: () => <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3h7A2.5 2.5 0 0 1 16 5.5v5A2.5 2.5 0 0 1 13.5 13H9l-3.5 3v-3A2.5 2.5 0 0 1 4 10.5z"/>,
    code: () => <path d="M7.5 6.5 4 10l3.5 3.5M12.5 6.5 16 10l-3.5 3.5"/>,
    project: () => <path d="M4 7h12M5.5 4.5h9M4 7v8a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V7"/>,
    file: () => <path d="M6 3h5.5L15 6.5V16a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1zM11.5 3v3.5H15"/>,
    clock: () => <path d="M10 3.5a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM10 6.5V10l2.5 1.5"/>,
    plus: () => <path d="M10 4.5v11M4.5 10h11"/>, bolt: () => <path d="M11 3 5 11h4.5L9 17l6-8h-4.5z"/>,
  }
  const Ico = (p) => <svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{ICONS[p.n]?.() ?? ICONS.bolt}</svg>
  // (las definiciones son funciones: un mismo nodo JSX no puede estar en dos sitios a la vez)
  const sections = () => {
    const r = results(), out = []
    for (const a of r) { let g = out.find(x => x.group === a.group); if (!g) out.push(g = { group: a.group, items: [] }); g.items.push(a) }
    return out
  }
  function moveTab(d) { const i = TABS.indexOf(tab()); setTab(TABS[(i + d + TABS.length) % TABS.length]); setSel(0) }
  function onKey(e) {
    if (e.isComposing || e.keyCode === 229) return
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close() }
    else if (e.key === 'ArrowDown') { e.preventDefault(); setSel(step(sel(), 1, results().length)) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setSel(step(sel(), -1, results().length)) }
    else if (e.key === 'Enter') { e.preventDefault(); emptySchedule() ? chooseProject() : run(results()[sel()]) }
    else if ((e.key === 'ArrowLeft' || e.key === 'ArrowRight') && !e.shiftKey && (!q() || (input && input.selectionStart === input.selectionEnd && (e.key === 'ArrowLeft' ? input.selectionStart === 0 : input.selectionStart === q().length)))) { e.preventDefault(); moveTab(e.key === 'ArrowRight' ? 1 : -1) }
    else if (e.key === 'Tab') { e.preventDefault(); const txt = q().trim(); done(() => { newConversation(null, 'chat'); if (txt) setPendingPrompt(txt); props.go('chat') })() }   // Componer: empieza una conversación con lo escrito
  }
  const flat = () => (showKeys() ? [] : results())
  // Atajos documentados (se muestran dentro de la paleta; escribir vuelve a la búsqueda)
  const MOD = (typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform || '')) ? '⌘' : 'Ctrl'
  const KEYS = () => [['pal.sc_palette', [MOD, 'K']], ['pal.sc_settings', [MOD, ',']], ['pal.sc_send', ['Enter']],
    ['pal.sc_newline', ['Shift', 'Enter']], ['pal.sc_slash', ['/']], ['pal.sc_close', ['Esc']],
    ['pal.sc_dock', [MOD, '`']], ['pal.sc_dock_max', [MOD, 'Shift', 'M']]]

  return (
    <Portal>
      <div class="pal-overlay" classList={{ leaving: leaving() }} onMouseDown={(e) => { if (e.target === e.currentTarget) close() }}>
        <div class="pal pal2" role="dialog" aria-modal="true" aria-label={t('pal.title')} onKeyDown={onKey} data-own-tab>
          <div class="pal-search">
            <input ref={(el) => { input = el; queueMicrotask(() => el.focus()) }} autofocus value={q()} onInput={(e) => { setShowKeys(false); setQ(e.currentTarget.value) }} placeholder={t('pal.search')}
              role="combobox" aria-expanded="true" aria-controls="pal-list" aria-autocomplete="list"
              aria-activedescendant={flat()[sel()] ? 'pal-' + flat()[sel()].id : undefined} aria-label={t('pal.search')} />
            <button class="ctl-close" onClick={close} aria-label={t('pal.sc_close')} title={t('pal.sc_close')}>
              <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M2.5 2.5l7 7M9.5 2.5l-7 7"/></svg>
            </button>
          </div>
          <div class="pal-tabs" role="tablist" aria-label={tp('pmn.tabs_palette')} style={`--n:${TABS.length};--i:${TABS.indexOf(tab())}`}>
            <For each={TABS}>{(k) => <button role="tab" tabindex={tab() === k ? 0 : -1} aria-selected={tab() === k} class={tab() === k ? 'on' : ''} onClick={() => { setTab(k); setSel(0); input?.focus() }}>{tabLabel(k)}</button>}</For>
          </div>
          <div class="pal-list" id="pal-list" role="listbox" ref={list}>
            <Show when={showKeys()}>
              <div role="group" aria-label={t('pal.shortcuts')} class="pal-keys">
                <div class="pal-group">{t('pal.shortcuts')}</div>
                <For each={KEYS()}>{([k, ks]) => (
                  <div class="pal-item pal-key-row"><span class="pal-label">{t(k)}</span>
                    <span class="pal-hint"><For each={ks}>{(x) => <kbd>{x}</kbd>}</For></span></div>
                )}</For>
              </div>
            </Show>
            <Show when={!showKeys()}>
            <Show when={flat().length} fallback={<div class="pal-empty">
              {tab() === 'scheduled' && !q() ? <Show when={loadedSchedules()} fallback="…">
                <Show when={!unavailable()} fallback={t('err.generic')}>
                  <p>{t('annual.no_tasks')}</p>
                  <button class="sch-btn" onClick={chooseProject}>{t('annual.create')}</button>
                </Show>
              </Show> : t('pal.no_results')}
            </div>}>
              <For each={sections()}>{(g) => (
                <div role="group" aria-label={g.group}>
                  <div class="pal-group" aria-hidden="true">{g.group}</div>
                  <For each={g.items}>{(a) => (
                    <div id={'pal-' + a.id} role="option" class="pal-item" aria-selected={flat()[sel()]?.id === a.id}
                      onMouseMove={() => setSel(flat().findIndex(x => x.id === a.id))} onClick={() => run(a)}>
                      <span class="pal-ico"><Ico n={a.icon || (a.id === 'new' ? 'plus' : 'bolt')} /></span>
                      <span class="pal-label">{a.label}</span>
                      <Show when={a.hint}><span class="pal-hint">{a.hint}</span></Show>
                      <Show when={flat()[sel()]?.id === a.id}><span class="pal-enter" aria-hidden="true"><svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M13 3.5v4A1.5 1.5 0 0 1 11.5 9H3.5M6 6.5 3.2 9 6 11.5"/></svg></span></Show>
                    </div>
                  )}</For>
                </div>
              )}</For>
            </Show>
            </Show>
          </div>
          <Show when={msg()}><div class="pal-msg" role="status">{msg()}</div></Show>
          <div class="pal-foot2">
            <span>{t('pal.sc_close')} <kbd>Esc</kbd></span>
            <span>{t('pal.change_type')} <kbd>←</kbd><kbd>→</kbd></span>
            <span class="cust-grow" />
            <span>{t('pal.compose')} <kbd>Tab</kbd></span>
          </div>
        </div>
      </div>
    </Portal>
  )
}
