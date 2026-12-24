import '../styles/SettingsPanel.css'
import { t as t17 } from './../stores/i18n.js'
import { ask } from '../services/dialog.js'
import { lastSample } from '../stores/framePacing.js'
/**
 * SettingsPanel.jsx — Configuración estilo ajustes de Claude.
 * Secciones a la izquierda, contenido a la derecha con toggles.
 * Incluye: General, MCP Tools, Memoria, Contexto, Alertas, Visuales, Código.
 */
import '../styles/settings-ui7.css'   // UI7: se carga con la página (no engorda el arranque)
import PluginStyles from './PluginStyles.jsx'
import { createSignal, createEffect, Show, For, onMount, batch, lazy, Suspense } from 'solid-js'
const CcAdvancedPanel = lazy(() => import('./CcAdvancedPanel.jsx'))   // I1: ganchos, precedencia, recetas, subagentes, auditoría, datos locales
const InstalledPanel = lazy(() => import('./InstalledPanel.jsx'))   // AD4 IN-07: tokens siempre activos, último uso, desactivar
const InstallHost = lazy(() => import('./InstallHost.jsx'))   // AD4 IN-02: plan de instalación (vista previa + aprobación)
const PromptCatalog = lazy(() => import('./PromptCatalog.jsx'))   // PERF: catálogo + traducciones en su propio trozo
import { Toggle, SettingRow } from './SettingControls.jsx'
import { setPendingPrompt } from '../stores/chat.js'
import * as S from '../stores/settings'
import { readDisplay } from '../services/display.js'
import { ALL_STYLES } from '../stores/bgstyles'
import { session, logout } from '../stores/auth'
import { isPro, diagAvailable } from '../stores/edition'
import { t, lang, setLang, LANGS } from '../stores/i18n.js'
import { tp } from '../services/pmnText.js'
import { errorMessage } from '../services/errors.js'
import { exportConversations } from '../stores/chat'
import BackupDialog from './BackupDialog.jsx'
import ChatImportDialog from './ChatImportDialog.jsx'
import axios from 'axios'
import MemorySettings from './MemorySettings.jsx'
import { nextTab } from '../services/tabs.js'
import ABPanel      from './ABPanel.jsx'
import InfoButton from './InfoButton.jsx'
import RegistryPanel from './RegistryPanel.jsx'
import AlertsWidget from './AlertsWidget.jsx'
import DeviceSettings from './DeviceSettings.jsx'
import ConnectorsSettings from './ConnectorsSettings.jsx'
import ModelsPanel  from './ModelsPanel.jsx'
import StorageSettings from './StorageSettings.jsx'
const GuideSettings = lazy(() => import('./GuideSettings.jsx'))
import PrivacySettings from './PrivacySettings.jsx'
import RoutingExplain from './RoutingExplain.jsx'
import MemoryBlocks from './MemoryBlocks.jsx'
import Dropdown from './Dropdown.jsx'
import SoundSettings from './SoundSettings.jsx'
import TemperatureSetting from './TemperatureSetting.jsx'
import VoiceSettings from './VoiceSettings.jsx'
import { COLOR_THEMES, themeVars, isFlatTheme } from '../services/colorthemes.js'
import Icon from './Icon'
import { viewMode, setViewMode } from '../stores/viewmode.js'
import { VIEW_MODES } from '../services/stepgroups.js'
import AdvancedDiagnosticsToggle from './advanced-diagnostics/AdvancedDiagnosticsToggle.jsx'   // ADV-DIAG

const SIcon = (props) => (
  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{props.children}</svg>
)
const SECTIONS = [
  { id: 'general',    label: 'General',      icon: () => <SIcon><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></SIcon> },
  { id: 'appearance', label: 'Apariencia',   icon: () => <SIcon><circle cx="13.5" cy="6.5" r="2.5"/><circle cx="6.5" cy="12" r="2.5"/><circle cx="15" cy="16" r="2.5"/><path d="M12 2a10 10 0 1 0 0 20"/></SIcon> },
  { id: 'models',     label: 'Modelos de IA', icon: () => <SIcon><path d="M12 2 L2 7l10 5 10-5z"/><path d="M2 17l10 5 10-5M2 12l10 5 10-5"/></SIcon> },
  { id: 'mcp',        label: 'Conectores',    icon: () => <SIcon><path d="M14 6l-4.22 5.63 1.25 1.67L8 16H4l4-5.34L6.75 9 11 3.34 14 6z"/><path d="M20 12l-3 4h-4l3-4z"/></SIcon> },
  { id: 'memory',     label: 'Memoria',      icon: () => <SIcon><path d="M9 3a3 3 0 0 0-3 3v0a3 3 0 0 0-3 3 3 3 0 0 0 1 5.83V18a3 3 0 0 0 5 2 3 3 0 0 0 5-2v-3.17A3 3 0 0 0 18 9a3 3 0 0 0-3-3 3 3 0 0 0-6 0z"/></SIcon> },
  { id: 'experiments', label: 'Experimentos', icon: () => <SIcon><path d="M9 3h6M10 3v6.5L4.6 18.6A2 2 0 0 0 6.3 21.5h11.4a2 2 0 0 0 1.7-2.9L14 9.5V3"/><path d="M7.5 15h9"/></SIcon> },
  { id: 'prompts',    label: 'Biblioteca de prompts', icon: () => <SIcon><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></SIcon> },
  { id: 'storage',    label: 'Almacenamiento', icon: () => <SIcon><ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14c0 1.7 4 3 9 3s9-1.3 9-3V5"/><path d="M3 12c0 1.7 4 3 9 3s9-1.3 9-3"/></SIcon> },
  { id: 'privacy',    label: 'Privacidad',   icon: () => <SIcon><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></SIcon> },
  { id: 'plan',       label: 'Plan',         icon: () => <SIcon><path d="M12 2l2.4 7.4H22l-6 4.5 2.3 7.1-6.3-4.6L5.7 21 8 14 2 9.4h7.6z"/></SIcon> },
]

// ── Capacidades (toggles funcionales que gatean comportamiento del backend) ──
function CapabilitiesSettings() {
  // Buscador (F81): por defecto DuckDuckGo y Wikipedia, con aviso; SearXNG solo
  // si el usuario configura SU instancia, para que sus búsquedas no salgan de su máquina.
  const [sxUrl, setSxUrl] = createSignal('')
  const [sxBusy, setSxBusy] = createSignal(false)

  /** Al ACTIVAR la salida de red se dice a qué servicios sale la consulta (F81). */
  async function cambiarRed(on) {
    if (on) {
      let lista = 'DuckDuckGo, Wikipedia'
      try {
        const r = await axios.get('/api/settings/web-search-info')
        lista = r.data.services.map(x => `${x.name} (${x.host})`).join(', ')
      } catch { /* si falla la consulta, se usa el texto por defecto */ }
      if (!await ask(t('cap.network_confirm').replace('{services}', lista))) return
    }
    S.setNetworkEgress(on)
  }
  const [sxNote, setSxNote] = createSignal('')
  // Retención del modelo en memoria: es el ajuste que más afecta a la latencia
  // percibida, porque evita recargar el modelo entre mensajes.
  const [keepAlive, setKeepAlive] = createSignal('30m')
  // Corpus de entrenamiento para Apolo: guarda conversaciones completas en
  // local, así que va desactivado hasta que el usuario lo encienda.
  const [corpus, setCorpus] = createSignal(null)
  const [corpusNote, setCorpusNote] = createSignal('')
  async function loadCorpus() {
    try { setCorpus((await axios.get('/api/training')).data) } catch { /* opcional */ }
  }
  async function toggleCorpus() {
    try { setCorpus((await axios.put('/api/training', { enabled: !corpus()?.enabled })).data) }
    catch (e) { setCorpusNote(errorMessage(e)) }
  }
  async function exportCorpus() {
    try {
      const r = (await axios.post('/api/training/export', {})).data
      setCorpusNote(`${r.train} + ${r.valid} → ${r.path}`)
    } catch (e) { setCorpusNote(errorMessage(e)) }
  }

  onMount(async () => {
    try { setSxUrl((await axios.get('/api/settings/searxng')).data.url || '') } catch { /* carga de fondo: un fallo puntual no debe molestar al usuario */ }
    try {
      const d = (await axios.get('/api/settings/keep-alive')).data
      setKeepAlive(d.keep_alive || '30m')
    } catch { /* carga de fondo: un fallo puntual no debe molestar al usuario */ }
    loadCorpus()
  })

  async function saveKeepAlive(valor) {
    setKeepAlive(valor)
    try { await axios.put('/api/settings/keep-alive', { keep_alive: valor }) } catch { /* carga de fondo: un fallo puntual no debe molestar al usuario */ }
  }

  async function saveSearxng() {
    setSxBusy(true); setSxNote('')
    try {
      const r = await axios.put('/api/settings/searxng', { url: sxUrl().trim() })
      if (!sxUrl().trim())      setSxNote(t('sx.using_public'))
      else if (r.data.reachable) setSxNote(t('sx.ok'))
      else                       setSxNote(t('sx.unreachable'))
    } catch (e) {
      setSxNote(errorMessage(e) || t('sx.unreachable'))
    } finally { setSxBusy(false) }
  }

  return (
    <div class="panel-page settingspanel-div-max-width-0" >
      <div class="settingspanel-div-display-1"><div class="settingspanel-div-font-size-2">{t('cap.title')}</div><InfoButton title={t('cap.title')} intro={t('info.cap.intro')} tip={t('info.cap.tip')} items={[
        { h: t('info.cap.1h'), d: t('info.cap.1d') },
        { h: t('info.cap.2h'), d: t('info.cap.2d') },
        { h: t('info.cap.3h'), d: t('info.cap.3d') },
        { h: t('info.cap.4h'), d: t('info.cap.4d') },
      ]} /></div>
      <div class="settingspanel-div-font-size-3">{t('cap.sub')}</div>

      {/* Visuales */}
      <div class="set-cap settingspanel-div-margin-4" >{t('cap.visuals')}</div>
      <SettingRow title={t('cap.artifacts')} desc={t('cap.artifacts_d')}>
        <Toggle checked={S.artifactsEnabled()} onChange={S.setArtifactsEnabled} />
      </SettingRow>
      <SettingRow title={t('cap.inline_viz')} desc={t('cap.inline_viz_d')}>
        <Toggle checked={S.inlineViz()} onChange={S.setInlineViz} />
      </SettingRow>
      <SettingRow title={t('inc.log')} desc={t('inc.log_d')}>
        <Toggle checked={S.incidentsLog()} onChange={S.setIncidentsLog} />
      </SettingRow>
      {/* UX-008: modo de vista de los pasos del agente (también con Ctrl+O) */}
      <SettingRow title={t('view.mode')} desc={t('view.mode_d')}>
        <div data-testid="view-mode"><Dropdown ariaLabel={t('view.mode')} value={viewMode()} onPick={setViewMode}
          options={VIEW_MODES.map(id => ({id, label:t('view.' + id)}))} /></div>
      </SettingRow>

      {/* Ejecución de archivos y red */}
      <div class="set-cap settingspanel-div-margin-4" >{t('cap.exec')}</div>
      <SettingRow title={t('cap.file_creation')} desc={t('cap.file_creation_d')}>
        <Toggle checked={S.fileCreation()} onChange={S.setFileCreation} />
      </SettingRow>
      <SettingRow title={t('cap.network')} desc={t('cap.network_d')}>
        <Toggle checked={S.networkEgress()} onChange={cambiarRed} />
      </SettingRow>
      <SettingRow title={t('cap.embed_download')} desc={t('cap.embed_download_d')}>
        <Toggle checked={S.embedAutoDownload()} onChange={S.setEmbedAutoDownload} />
      </SettingRow>
      <SettingRow title={t('cap.ollama_autostart')} desc={t('cap.ollama_autostart_d')}>
        <Toggle checked={S.ollamaAutostart()} onChange={S.setOllamaAutostart} />
      </SettingRow>
      <SettingRow title={t('cap.trace_content')} desc={t('cap.trace_content_d')}>
        <Toggle checked={S.traceContent()} onChange={S.setTraceContent} />
      </SettingRow>

      {/* Corpus para Apolo: pares pregunta-respuesta + valoraciones, en local. */}
      <SettingRow title={t('tr.title')} desc={t('tr.desc')}>
        <Toggle checked={!!corpus()?.enabled} onChange={toggleCorpus} />
      </SettingRow>
      <Show when={corpus()?.enabled}>
        <div class="settingspanel-div-display-5">
          <span>{corpus().total} {t('tr.samples')} · <Icon name="thumbsUp" size={12} /> {corpus().positive} · <Icon name="thumbsDown" size={12} /> {corpus().negative}</span>
          <button class="btn btn-glass settingspanel-button-font-size-6" 
                  disabled={!corpus().positive} onClick={exportCorpus}>{t('tr.export')}</button>
          <Show when={corpusNote()}><span class="settingspanel-span-font-family-7">{corpusNote()}</span></Show>
        </div>
      </Show>

      {/* Retención del modelo: el ajuste con más impacto en la latencia. */}
      <SettingRow title={t('ka.title')} desc={t('ka.desc')}>
        <Dropdown ariaLabel={t('ka.title')} value={keepAlive()} onPick={saveKeepAlive}
          options={['0','5m','30m','2h','-1'].map((id,i)=>({id,label:[t('ka.never'),'5 min','30 min','2 h',t('ka.always')][i]}))} />
      </SettingRow>

      {/* Buscador: por defecto DuckDuckGo y Wikipedia. Quien quiera privacidad
          total puede levantar su SearXNG con un solo comando. */}
      <Show when={S.networkEgress()}>
        <div class="settingspanel-div-background-8">
          <div class="settingspanel-div-font-size-9">
            {t('sx.title')}
          </div>
          <div class="settingspanel-div-font-size-10">
            {t('sx.desc')}
          </div>
          <div class="settingspanel-div-display-11">
            <input value={sxUrl()} onInput={e => setSxUrl(e.target.value)}
                   placeholder="http://localhost:8888"
                   class="settingspanel-input-flex-12" />
            <button class="btn btn-glass settingspanel-button-font-size-13" 
                    disabled={sxBusy()} onClick={saveSearxng}>
              {sxBusy() ? t('sx.checking') : t('sx.save')}
            </button>
          </div>
          <Show when={sxNote()}>
            <div class="settingspanel-div-font-size-14">{sxNote()}</div>
          </Show>
          <div class="settingspanel-div-font-size-15">
            docker run -d -p 8888:8080 searxng/searxng
          </div>
        </div>
      </Show>

      {/* General */}
      <div class="set-cap settingspanel-div-margin-4" >{t('cap.general')}</div>
      <SettingRow title={t('cap.model_fallback')} desc={t('cap.model_fallback_d')}>
        <Toggle checked={S.modelFallback()} onChange={S.setModelFallback} />
      </SettingRow>

      <div class="settingspanel-div-margin-top-16">
        {t('cap.note')}
      </div>
    </div>
  )
}

/** Experimentos: lo que se hace con los modelos para elegir el mejor — comparar (A/B) y versionar/promover (registro). */
function ExperimentsSettings(props) {
  const [tab, setTab] = createSignal(props.initialTab || 'ab')
  const [installedKey, setInstalledKey] = createSignal(0)   // tras instalar, la lista de «Instalado» se vuelve a leer
  const TABS = [['ab', 'settings.abtesting'], ['registry', 'settings.registry'], ['cc', 'pmn.adv_tab'], ['installed', 'pmn.ins_title']]
  return (
    <div>
      <div class="panel-page settingspanel-div-max-width-17" >
        <div class="settingspanel-div-font-size-18">{t('settings.experiments')}</div>
        <div class="settingspanel-div-font-size-19">{t('exp.sub')}</div>
        {/* UI-04: la píldora se desliza con transform (mismo patrón que Chat/Code); ←/→/Inicio/Fin cambian de pestaña */}
        <div class="exp-tabs" role="tablist" aria-label={t('settings.experiments')} data-idx={TABS.findIndex(([id]) => id === tab())}
          onKeyDown={(e) => {
            const to = nextTab(TABS.map(([id]) => id), tab(), e.key, document.dir === 'rtl')
            if (to) { e.preventDefault(); setTab(to); document.getElementById(`exp-tab-${to}`)?.focus() }
          }}>
          <span class="exp-thumb" aria-hidden="true" />
          <For each={TABS}>
            {([id, k]) => (
              <button role="tab" id={`exp-tab-${id}`} tabindex={tab() === id ? 0 : -1} aria-selected={tab() === id} aria-controls="exp-body"
                classList={{ on: tab() === id }} onClick={() => setTab(id)}>{k.startsWith('pmn.') ? tp(k) : t(k)}</button>
            )}
          </For>
        </div>
      </div>
      <div id="exp-body" role="tabpanel" aria-labelledby={`exp-tab-${tab()}`}>
        <Show when={tab() === 'ab'}><ABPanel /></Show>
        <Show when={tab() === 'registry'}><RegistryPanel /></Show>
        <Show when={tab() === 'cc'}><Suspense fallback={null}><CcAdvancedPanel /></Suspense></Show>
        <Show when={tab() === 'installed'}>
          <Suspense fallback={null}>
            <div class="panel-page settingspanel-div-max-width-0" ><InstallHost onInstalled={() => setInstalledKey(installedKey() + 1)} />
              <For each={[installedKey()]}>{() => <InstalledPanel />}</For></div>
          </Suspense>
        </Show>
      </div>
    </div>
  )
}

export default function SettingsPanel(props) {
  // UI7: grupos sobrios estilo ajustes de ChatGPT (Cuenta · Aplicación · IA · Datos y privacidad · Integraciones)
  const groups = [
    ['sg_account', ['profile']],
    ['sg_app', ['general','appearance','voice']],
    ['sg_ai', ['models','capabilities','memory','prompts','experiments']],
    ['sg_data', ['privacy','storage']],
    ['sg_integrations', ['mcp']],
  ]
  const gname = g => t('ui7.' + g)
  const sections = new Map(SECTIONS.map(s => [s.id,s]))
  const extra = {
    profile: ['desk19.account','user'], sounds: ['desk19.sound','volume'], voice: ['settings.voice','mic'],
    alerts: ['settings.alerts','bell'], device: ['llm.device','monitor'], capabilities: ['settings.capabilities','sparkle'],
  }
  for (const [id,[key,icon]] of Object.entries(extra)) sections.set(id,{id,key,icon:()=> <Icon name={icon} size={16}/>})
  const aliases = { security:'privacy', abtesting:'experiments', registry:'experiments', guide:'general' }
  const merged = { profile:['plan'], general:['alerts','device'], voice:['sounds'],  }
  const owner = id => Object.keys(merged).find(k => merged[k].includes(id)) || id
  const resolve = id => ['guide','security'].includes(id) ? id : owner(sections.has(id) ? id : aliases[id] || 'general')
  const selected = () => aliases[section()] || section()
  const [section, setSectionRaw] = createSignal(resolve(props.initialSection))
  const [q,setQ] = createSignal('')
  const expTab = () => props.initialSection === 'registry' ? 'registry' : 'ab'
  const label = id => t(sections.get(id)?.key || 'settings.' + id)
  const normalize = v => v.normalize('NFD').replace(/[\u0300-\u036f]/g,'').trim().toLowerCase()
  const matches = id => [id,...(merged[id] || []).filter(key => key !== 'plan')].some(k => normalize(label(k)+' '+k).includes(normalize(q())))
  const visible = () => groups.flatMap(([,ids]) => ids.filter(matches))
  let cfgEl, search
  function setSection(id) {
    setSectionRaw(resolve(id))
    if (cfgEl) {
      cfgEl.scrollTop = 0
      if (owner(id) !== id) queueMicrotask(() => cfgEl.querySelector('[data-merged="'+id+'"]')?.scrollIntoView({block:'start'}))
    }
  }
  createEffect(() => setSection(props.initialSection))
  function keyNav(e) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'f') {
      e.preventDefault(); search.focus(); search.select()
    } else if (e.key === 'Escape' && q()) {
      e.stopPropagation(); setQ(''); search.focus()
    }
  }
  function navKey(e) {
    const ids = visible()
    if (!ids.length) return
    if (e.target === search && e.key === 'Enter') { e.preventDefault(); setSection(ids[0]); return }
    if (!['ArrowDown','ArrowUp'].includes(e.key)) return
    e.preventDefault()
    const pos = ids.indexOf(e.target.dataset.section)
    const next = pos < 0 ? 0 : (pos + (e.key === 'ArrowDown' ? 1 : -1) + ids.length) % ids.length
    e.currentTarget.querySelector('[data-section="'+ids[next]+'"]')?.focus()
  }
  return (
    <div class="settings18 settings19 s7" onKeyDown={keyNav}>
      {/* Sub-navegación izquierda (estilo Ajustes del Sistema: buscador + iconos de color) */}
      <nav class="cfg-nav" onKeyDown={navKey} aria-label={t('settings.title')}>
        <div class="cfg-search">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
          <input ref={search} type="search" value={q()} onInput={e => setQ(e.currentTarget.value)} placeholder={t('set.search')} aria-label={t('set.search')} />
        </div>
        <For each={groups}>{([group,ids]) =>
          <Show when={ids.some(matches)}>
            <section class="cfg-group" aria-label={gname(group)}>
              <div class="cfg-group-name">{gname(group)}</div>
              <For each={ids.filter(matches)}>{id =>
                <button class="cfg-item" data-section={id} classList={{on:selected()===id}}
                  aria-current={selected()===id?'page':undefined} onClick={() => setSection(id)}>
                  <span class="cfg-ico">{sections.get(id).icon()}</span>
                  <span class="cfg-label">{label(id)}</span>
                </button>}
              </For>
            </section>
          </Show>}
        </For>
        <Show when={!visible().length}><div class="cfg-none">{t('set.search_none')}</div></Show>
      </nav>

      {/* Contenido derecha */}
      <section class="cfg-work" aria-labelledby="cfg-current">
        <header class="cfg-current" id="cfg-current">
          <h2>{t('settings.title')}<span class="cfg-crumb" aria-hidden="true">/</span><span class="cfg-crumb-g">{label(section())}</span></h2>
        </header>
        <div class="cfg-content cfg-enter" ref={cfgEl}>
        {/* Un recurso que carga dentro de una sección no debe apagar la ventana entera ni devolverla al principio */}
        <Suspense fallback={null}>
        <Show when={section()==='general'}>
          <GeneralSettings onOpenProfile={() => setSection('profile')} onOpenAppearance={() => setSection('appearance')} />
        </Show>
        <Show when={section()==='capabilities'}><CapabilitiesSettings /></Show>
        <Show when={section()==='voice'}><div data-merged="sounds"><SoundSettings /></div></Show>
        <Show when={section()==='voice'}><VoiceSettings /></Show>
        <Show when={section()==='general'}><div data-merged="alerts"><AlertsWidget /></div></Show>
        <Show when={section()==='general'}>
          <SettingRow title={t('dg.basic')} desc={t('dg.state')}>
            <button type="button" class="btn btn-glass btn-sm" data-open-diagnostics onClick={() => window.dispatchEvent(new CustomEvent('adv-diag:go'))}>{t('sto.open')}</button>
          </SettingRow>
          <Show when={diagAvailable()}><AdvancedDiagnosticsToggle /></Show>
          <div data-merged="device"><DeviceSettings /></div>
        </Show>
        
        <Show when={section()==='appearance'}><AppearanceSettings /></Show>
        <Show when={section()==='models'}><ModelsPanel /><Show when={isPro()}><RoutingExplain /></Show></Show>
        <Show when={section()==='mcp'}><ConnectorsSettings /></Show>
        <Show when={section()==='memory'}><MemorySettings /><MemoryBlocks /></Show>
        <Show when={section()==='experiments'}><ExperimentsSettings initialTab={expTab()} /></Show>
        {/* Catálogo de prompts prefabricados: se guardan en la biblioteca propia
            para tenerlos a mano en el chat. */}
        <Show when={section()==='prompts'}>
          <div class="panel-page plib-page">
            <Suspense fallback={null}><PromptCatalog title={t('pcat.title')} onUse={(body) => { setPendingPrompt(body); window.dispatchEvent(new CustomEvent('andromeda:go-chat')) }} /></Suspense>
          </div>
        </Show>
        <Show when={section()==='storage'}><StorageSettings /></Show>
        <Show when={section()==='guide'}><Suspense fallback={null}><GuideSettings onClose={props.onClose} /></Suspense></Show>
        <Show when={section()==='security'}><PrivacySettings onGo={setSection} view="security" /></Show>
        <Show when={section()==='privacy'}><PrivacySettings onGo={setSection} /></Show>
        <Show when={section()==='profile'}><div data-merged="plan"><AccountPreview /></div></Show>
        </Suspense>
        </div>
      </section>
    </div>
  )
}

// ── Toggle estilo iOS ──────────────────────────────────────────────────────
// ── General ────────────────────────────────────────────────────────────────
function GeneralSettings(props) {
  const [screenInfo, setScreenInfo] = createSignal({})
  createEffect(() => {
    lastSample()
    const info = window.pywebview?.api?.display_pacing
    if (info) info().then(setScreenInfo).catch(() => {})
  })
  const pacing = () => [
    screenInfo().maximumHz && tp('thr.display').replace('{n}', screenInfo().maximumHz),
    lastSample() && (window.pywebview?.api?.display_pacing && screenInfo().maximumHz ? 'WebKit · ' : '') + lastSample().fps + ' FPS',
    screenInfo().lowPower && tp('thr.lowpower'),
    lastSample()?.fps < 45 && t('fps.capped'),
  ].filter(Boolean).join(' · ')

  const [welcomeMsg, setWelcomeMsg] = createSignal('')   // BOOT-02
  // Si ya está programada para el próximo arranque, se dice (la opción es temporal, solo para probar la bienvenida)
  fetch('/api/health/welcome').then(r => r.ok ? r.json() : null).then(j => { if (j?.replay) setWelcomeMsg(t('wel.done')) }).catch(() => {})
  const [showBackup, setShowBackup] = createSignal(false)
  const [showChatImport, setShowChatImport] = createSignal(false)
  // Todos los ajustes viven en el store compartido (stores/settings.js)
  const [userMenu, setUserMenu] = createSignal(false)
  const [acctMsg, setAcctMsg] = createSignal(false)

  return (
    <div class="panel-page settingspanel-div-max-width-0" >
      <div class="settingspanel-div-font-size-18">{t('settings.general')}</div>
      <div class="settingspanel-div-font-size-21">{t('set.general_title')}</div>

      <Show when={session()}>
        <div class="card settingspanel-div-display-22" >
          <button onClick={() => setUserMenu(v => !v)}
            class="settingspanel-button-display-23"
            title={t('set.account_opts')}>
            <div class="settingspanel-div-width-24">
              {(session()?.username || '?')[0].toUpperCase()}
            </div>
            <div class="settingspanel-div-min-width-25">
              <div class="settingspanel-div-font-size-26">
                {session()?.username}
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="var(--text-3)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" data-view="settingspanel-0" style={`--settingspanel-0-transform:rotate(${userMenu() ? 180 : 0}deg)`}><polyline points="6 9 12 15 18 9"/></svg>
              </div>
            </div>
          </button>

          {/* Menú desplegable */}
          <Show when={userMenu()}>
            <div class="settingspanel-div-position-27">
              <button onClick={() => { setUserMenu(false); props.onOpenProfile?.() }}
                class="settingspanel-button-display-28"
                onMouseEnter={e => e.currentTarget.style.background='var(--hover-surface)'}
                onMouseLeave={e => e.currentTarget.style.background='none'}>
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
                {t17('settings.view_and_edit_profile_ui')}
              </button>
              <button onClick={() => { setUserMenu(false); props.onOpenAppearance?.() }}
                class="settingspanel-button-display-28"
                onMouseEnter={e => e.currentTarget.style.background='var(--hover-surface)'}
                onMouseLeave={e => e.currentTarget.style.background='none'}>
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>
                {t17('settings.appearance_ui')}
              </button>
              <div class="settingspanel-div-height-29" />
              <button onClick={() => { setUserMenu(false); logout() }}
                class="settingspanel-button-display-30"
                onMouseEnter={e => e.currentTarget.style.background='var(--hover-surface)'}
                onMouseLeave={e => e.currentTarget.style.background='none'}>
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/></svg>
                {t17('settings.sign_out_ui')}
              </button>
            </div>
          </Show>
        </div>
      </Show>

      {/* Sin sesión: cuentas todavía no disponibles en Lite (llegan con Pro) */}
      <Show when={!session()}>
        <div class="card settingspanel-div-margin-bottom-31" >
          <div class="settingspanel-div-display-32">
            <div class="settingspanel-div-display-33">
              <div class="settingspanel-div-width-34">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="var(--text-2)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
              </div>
              <div class="settingspanel-div-min-width-25">
                <div class="settingspanel-div-font-size-35">{t('gen.account')}</div>
                <div class="settingspanel-div-font-size-36">{t('set.local_hint')}</div>
              </div>
            </div>
            <button class="btn btn-glass settingspanel-button-font-size-37"  onClick={() => setAcctMsg(v => !v)}>{t('ui2.create_account')}</button>
          </div>
          <Show when={acctMsg()}>
            <div class="ios-note settingspanel-div-margin-top-38" >
              <Icon name="construction" size={16} />
              <span>{t('ui2.cloud_soon')}<b>Andromeda Pro</b>{t('set.sync_note')}</span>
            </div>
          </Show>
        </div>
      </Show>

      <Show when={isPro()}>
        <div class="set-cap settingspanel-div-margin-39" >{t('set.advanced')}</div>
        <SettingRow title={t('set.advanced_mode')} desc={t('gen.advanced_desc')}>
          <Toggle checked={S.advancedMode()} onChange={S.setAdvancedMode} />
        </SettingRow>
        <Show when={S.advancedMode()}>
          <div class="ios-note ios-note-ok settingspanel-div-margin-bottom-40" >
            {t17('settings.ai_lab_statistics_and_ui')}
          </div>
        </Show>
      </Show>

      <div class="set-cap settingspanel-div-margin-4" >{t('ui2.chat_behavior')}</div>
      <SettingRow title={t('set.streaming_tok')} desc={t('gen.stream_desc')}>
        <Toggle checked={S.streamTokens()} onChange={S.setStreamTokens} />
      </SettingRow>
      <SettingRow title={t('set.auto_title')} desc={t('gen.autotitle_desc')}>
        <Toggle checked={S.autoTitle()} onChange={S.setAutoTitle} />
      </SettingRow>
      <SettingRow title={t('set.save_history')} desc={t('gen.persist_desc')}>
        <Toggle checked={S.saveHistory()} onChange={S.setSaveHistory} />
      </SettingRow>
      <SettingRow title={t('set.backup_migrate')} desc={t('gen.backup_desc')}>
        <div class="settingspanel-div-display-41">
          <button class="btn btn-glass settingspanel-button-font-size-42"  onClick={async () => {
            try {
              const r = await exportConversations()
              if (r?.method === 'file') {
                await ask(`${t('set.export')}: ${r.path}\n\n(${t('bk.conversations')}: ${r.conversations}, ${t('bk.memories')}: ${r.memories})`, 'notice')
              }
            } catch (e) { await ask(t('set.export') + ': ' + (e?.message || t('err.generic')), 'notice') }
          }}>{t('set.export')}</button>
          <button class="btn btn-glass settingspanel-button-font-size-42"  onClick={() => setShowBackup(true)}>{t('set.restore')}</button>
          <Show when={showBackup()}><BackupDialog onClose={() => setShowBackup(false)} /></Show>
        </div>
      </SettingRow>
      <SettingRow title={t('set.import_chats')} desc={t('gen.import_chats_desc')}>
        <button class="btn btn-glass settingspanel-button-font-size-42"  onClick={() => setShowChatImport(true)}>{t('ci.choose')}</button>
        <Show when={showChatImport()}><ChatImportDialog onClose={() => setShowChatImport(false)} /></Show>
      </SettingRow>

      <div class="set-cap settingspanel-div-margin-4" >{t('style.title')}</div>
      <SettingRow title={t('style.title')} desc={t('style.desc')}>
        <div class="seg seg-wrap" role="group" aria-label={t('style.title')}>
          <For each={['normal', 'concise', 'explanatory', 'formal', 'friendly', 'tutor', 'custom']}>
            {(v) => <button class="seg-b" classList={{ on: S.responseStyle() === v }} aria-pressed={S.responseStyle() === v}
              onClick={() => S.setResponseStyle(v)}>{t(`style.${v}`)}</button>}
          </For>
        </div>
      </SettingRow>
      <Show when={S.responseStyle() === 'custom'}>
        <textarea class="g-input settingspanel-textarea-width-43" rows="3" maxLength="600" aria-label={t('style.custom')} placeholder={t('style.custom_ph')}
          value={S.styleCustom()} onInput={(e) => S.setStyleCustom(e.currentTarget.value)}
           />
      </Show>

      <PluginStyles value={S.responseStyle()} onPick={S.setResponseStyle} />

      <div class="set-cap settingspanel-div-margin-4" >{t('set.chat_view')}</div>
      <SettingRow title={t('set.show_latency')} desc={t('gen.show_latency_desc')}>
        <Toggle checked={S.showLatency()} onChange={S.setShowLatency} />
      </SettingRow>
      <SettingRow title={t('think.setting')} desc={t('think.setting_desc')}>
        <Toggle checked={S.showThinking()} onChange={S.setShowThinking} />
      </SettingRow>
      <SettingRow title={t('sug.setting')} desc={t('sug.setting_desc')}>
        <Toggle checked={S.followUps()} onChange={S.setFollowUps} />
      </SettingRow>
      <Show when={isPro()}>
        <SettingRow title={t('set.spec_badges')} desc={t('gen.showais_desc')}>
          <Toggle checked={S.showBadges()} onChange={S.setShowBadges} />
        </SettingRow>
      </Show>
      {/* BOOT-02: repetir la Bienvenida en el próximo arranque (la decide first_run.json, no la interfaz) */}
      <SettingRow title={t('wel.title')} desc={welcomeMsg() || t('wel.desc')}>
        <button class="btn btn-glass" onClick={async () => {
          try { const r = await fetch('/api/health/welcome/replay', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }); setWelcomeMsg(r.ok ? t('wel.done') : t('err.generic')) } catch { setWelcomeMsg(t('err.generic')) }
        }}>{t('wel.btn')}</button>
      </SettingRow>
      {/* VIS-04: dos densidades (antes un interruptor). En 1.2, Code usa siempre la compacta en listas y tablas. */}
      <SettingRow title={t('dn.title')} desc={t('dn.desc')}>
        <div class="seg" role="group" aria-label={t('dn.title')}>
          <For each={S.DENSITIES}>
            {(v) => <button class="seg-b" classList={{ on: S.density() === v }} aria-pressed={S.density() === v} onClick={() => S.setDensity(v)}>{t('dn.' + v)}</button>}
          </For>
        </div>
      </SettingRow>
      <SettingRow title={t('fps.title')} desc={t('fps.desc') + ' ' + pacing()}>
        <div class="seg" role="group" aria-label={t('fps.title')}>
          <For each={['auto', '60', '120']}>
            {(v) => <button class="seg-b" classList={{ on: S.fluidity() === v }} aria-pressed={S.fluidity() === v}
              onClick={() => S.setFluidity(v)}>{v === 'auto' ? t('disp.auto') : `${v} fps`}</button>}
          </For>
        </div>
      </SettingRow>

      <div class="set-cap settingspanel-div-margin-4" >{isPro() ? t('gen.orchestration') : t('gen.responses')}</div>
      <Show when={isPro()}>
        <SettingRow title={t('set.parallel_default')} desc={t('gen.parallel_desc')}>
          <Selector value={S.defaultParallel()} onChange={S.setDefaultParallel} options={[['auto','Auto'],['1','1'],['2','2'],['3','3'],['4','4']]} />
        </SettingRow>
      </Show>
      <TemperatureSetting />

    </div>
  )
}

function Selector(props) {
  return (
    <Dropdown ariaLabel={t('set.parallel_default')} value={props.value} onPick={props.onChange}
      options={props.options.map(([id,label])=>({id,label}))} />
  )
}

// ── Apariencia (tema, orbes, código) ────────────────────────────────────────

/** Un tema de color es un paquete: tinte (colorTheme) + focos + acento. */
function pickColorTheme(c) {
  // En un solo lote: tema, focos y acento se aplican a la vez (una sola mezcla) y no en tres tiempos
  batch(() => {
    S.setColorTheme(c.id)
    if (!c.flat) { S.setOrbCustom(true); S.setOrbColors([...c.orbs]) }   // el plano conserva los focos del tema anterior por si se vuelve
    S.setAccent(c.accent)
  })
}

function AppearanceSettings() {
  const DISP = readDisplay()
  return (
    <div class="panel-page ap-page">
      <div class="panel-page-header"><div>
        <div class="panel-page-title">{t('settings.appearance')}</div>
        <div class="panel-page-sub">{t('set.general_sub')}</div>
      </div></div>

      {/* Idioma */}
      <div class="set-cap">{t('settings.language')}</div>
      <SettingRow title={t('settings.language')} desc={t('settings.language_desc')}>
        <Dropdown value={lang()} options={LANGS.map(l => ({ id: l.id, label: l.label, hint: l.flag }))} onPick={setLang}
          ariaLabel={t('settings.language')} width="200px" align="right" />
      </SettingRow>

      {/* Modo (claro / oscuro) */}
      <div class="set-cap">{t('ap.mode')}</div>
      <div class="ap-tiles" role="radiogroup" aria-label={t('ap.mode')}>
        <ThemeCard active={S.theme()!=='light'} onClick={() => S.setTheme('dark')}  name={t("ui2.theme_dark")}
                   bg={S.designAtLeast('1.1') ? '#1e1e1e' : '#13141f'} fg="#f5f5f7" />
        <ThemeCard active={S.theme()==='light'} onClick={() => S.setTheme('light')} name={t("ui2.theme_light")}
                   bg={S.designAtLeast('1.1') ? '#f5f5f7' : '#f4f6fb'} fg="#14151f" />
      </div>

      {/* Color de acento */}
      <div class="set-cap">{t('ap.accent')}</div>
      <div class="accent-row" role="radiogroup" aria-label={t('ap.accent')}>
        <For each={S.ACCENTS}>
          {(a) => (
            <button role="radio" aria-checked={S.accent() === a.id} title={t('ap.accent_' + a.id)}
                    class={`accent-dot${S.accent() === a.id ? ' active' : ''}`}
                    data-paint="background" style={{ "--paint": a.fill || a.color }}
                    onClick={() => S.setAccent(a.id)} />
          )}
        </For>
      </div>

      {/* Tema de color (paquete: fondo + focos + acento) */}
      <div class="set-cap">{t('ct.title')}</div>
      <div class="ap-sub">{t('ct.desc')}</div>
      <div class="ct-grid" role="radiogroup" aria-label={t('ct.title')}>
        <For each={COLOR_THEMES}>
          {(c) => {
            const v = () => themeVars(c.id, S.theme() === 'light' ? 'light' : 'dark')
            return (
              <button class="ct-card" role="radio" aria-checked={S.colorTheme() === c.id} onClick={() => pickColorTheme(c)}>
                <span class="ct-prev" data-paint="background" style={{ "--paint": v()['--bg-1'] }}>
                  <Show when={!c.flat}>
                    <i class="theme-orb-0" style={{ "--orb": c.orbs[0] }} />
                    <i class="theme-orb-1" style={{ "--orb": c.orbs[1] }} />
                    <i class="theme-orb-2" style={{ "--orb": c.orbs[2] }} />
                  </Show>
                  <b data-paint="background" style={{ "--paint": v()['--glass-bright'] }} />
                  <em data-paint="background" style={{ "--paint": (S.ACCENTS.find(a => a.id === c.accent) || S.ACCENTS[0]).color }} />
                </span>
                <span class="ct-name">{t('ct.' + c.id)}</span>
              </button>
            )
          }}
        </For>
      </div>

      {/* El tema Plano no tiene fondo animado: sus ajustes (estilo, focos, colores) no aplican y se ocultan hasta elegir otro tema */}
      <Show when={!isFlatTheme(S.colorTheme())}>
        <div class="ap-bgsect">
      <div class="set-cap settingspanel-div-margin-39" >{t('ui2.animated_bg')}</div>
      <SettingRow title={t('set.bg_color')} desc={t('set.bg_desc')}>
        <Toggle checked={S.orbsOn()} onChange={S.setOrbsOn} />
      </SettingRow>

      <Show when={S.orbsOn()}>
        <div class="settingspanel-div-padding-45">
          <div class="settingspanel-div-font-size-46">{t('ui2.bg_style')}</div>
          {/* UI2 16-dic: cinco fondos «Andromeda Field» (services/field.js); todos en bucle sin cortes y con la misma colorimetría */}
          <div class="a2-bgpick" role="group" aria-label={t('ui2.bg_style')}>
            <For each={ALL_STYLES}>
              {(id) => (
                <button class="a2-bgopt" aria-pressed={S.effectiveBgStyle() === id} onClick={() => S.setBgStyle(id)}>
                  <span class={`a2-thumb a2-thumb-${id}`} aria-hidden="true" />
                  <b>{t(`bgf.${id}`)}</b>
                  <small>{t(`bgf.${id}_d`)}</small>
                </button>
              )}
            </For>
          </div>
        </div>
      </Show>

      <Show when={S.orbsOn()}>
        <SettingRow title={`${t('bgf.speed')}: ${S.orbSpeed().toFixed(1)}×`} desc={t('bgf.speed_d')}>
          <input type="range" min="0.4" max="2" step="0.1" value={S.orbSpeed()} aria-label={`${t('bgf.speed')}: ${S.orbSpeed().toFixed(1)}×`}
            onInput={e => S.setOrbSpeed(parseFloat(e.target.value))}
            class="settingspanel-input-width-47" />
        </SettingRow>
        <SettingRow title={`${t('bgf.detail')}: ${Math.round(S.orbIntensity()*100)}%`} desc={t('bgf.detail_d')}>
          <input type="range" min="0.4" max="1.4" step="0.1" value={S.orbIntensity()} aria-label={`${t('bgf.detail')}: ${Math.round(S.orbIntensity()*100)}%`}
            onInput={e => S.setOrbIntensity(parseFloat(e.target.value))}
            class="settingspanel-input-width-47" />
        </SettingRow>
        <SettingRow title={t('set.custom_colors')} desc={t('set.customcolors_desc')}>
          <Toggle checked={S.orbCustom()} onChange={S.setOrbCustom} />
        </SettingRow>
        <Show when={S.orbCustom()}>
          <div class="settingspanel-div-display-48">
            <For each={[0,1,2]}>
              {(i) => (
                <label class="settingspanel-label-display-49">
                  {t(['bgf.c_bottom','bgf.c_mid','bgf.c_top'][i])}
                  <input type="color" value={S.orbColors()[i]}
                    onInput={e => { const c = [...S.orbColors()]; c[i] = e.target.value; S.setOrbColors(c) }}
                    class="settingspanel-input-width-50" />
                </label>
              )}
            </For>
          </div>
        </Show>
      </Show>

        </div>
      </Show>

      <div class="set-cap settingspanel-div-margin-4" >{t('disp.detected')}: {DISP.tier.toUpperCase()} · {DISP.physicalWidth}px · ×{DISP.dpr}</div>
      <SettingRow title={t('disp.scale')} desc={t('disp.scale_desc')}>
        <div class="seg" role="group" aria-label={t('disp.scale')}>
          <For each={['auto', 1, 1.25, 1.5]}>
            {(v) => <button class="seg-b" classList={{ on: S.uiScale() === v }} aria-pressed={S.uiScale() === v}
              onClick={() => S.setUiScale(v)}>{v === 'auto' ? t('disp.auto') : `${Math.round(v * 100)}%`}</button>}
          </For>
        </div>
      </SettingRow>
      <SettingRow title={t('disp.quality')} desc={t('disp.quality_desc')}>
        <div class="seg" role="group" aria-label={t('disp.quality')}>
          <For each={['auto', 'high', 'balanced', 'low']}>
            {(v) => <button class="seg-b" classList={{ on: S.renderQuality() === v }} aria-pressed={S.renderQuality() === v}
              onClick={() => S.setRenderQuality(v)}>{t(`disp.${v}`)}</button>}
          </For>
        </div>
      </SettingRow>

      <SettingRow title={t('set.ui_anim')} desc={t('set.animations_desc')}>
        <Toggle checked={S.animationsOn()} onChange={S.setAnimationsOn} />
      </SettingRow>
      <SettingRow title={t('ap.reduce_transp')} desc={t('ap.reduce_transp_d')}>
        <Toggle checked={S.reduceTransparency()} onChange={S.setReduceTransparency} />
      </SettingRow>

      <div class="set-cap settingspanel-div-margin-4" >{t('set.code_blocks')}</div>
      <SettingRow title={t('set.syntax_hl')} desc={t('set.codecolor_desc')}>
        <Toggle checked={S.syntaxHl()} onChange={S.setSyntaxHl} />
      </SettingRow>
      <SettingRow title={t('set.line_numbers')} desc={t('set.linenums_desc')}>
        <Toggle checked={S.lineNumbers()} onChange={S.setLineNumbers} />
      </SettingRow>
    </div>
  )
}

function ThemeCard(props) {
  return (
    <button class="ap-tile" role="radio" aria-checked={!!props.active} onClick={props.onClick}>
      <span class={`ap-prev${props.d12 ? ' ap-prev-d12' : ''}`} data-paint="background" style={{ "--paint": props.bg }}>
        <span data-paint="color" style={{ "--paint": props.fg }}>Aa</span>
      </span>
      <span class="ap-lbl">{props.name}</span>
    </button>
  )
}

function AccountPreview() {
  const [soon, setSoon] = createSignal(false)
  return (
    <section class="account-preview">
      <h2>{t('desk19.account')}</h2>
      <p>{t('account.building')}</p>
      <button type="button" class="btn btn-glass" onClick={() => setSoon(true)}>
        {t('ui2.create_account')}
      </button>
      <p role="status">{soon() ? t('account.soon') : ''}</p>
    </section>
  )
}
