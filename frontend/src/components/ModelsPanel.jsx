import '../styles/ModelsPanel.css'
import { t as t17 } from './../stores/i18n.js'
import { toast } from './Toaster.jsx'
/**
 * ModelsPanel.jsx — Gestión de especialistas iOS 26.
 * Activar/desactivar IAs, asignar modelo de Ollama, ver info de cada una.
 */
import { tp } from '../services/pmnText.js'
import { StateBlocked, StateEmpty } from './State'
import { createSignal, createEffect, createResource, onMount, For, Show } from 'solid-js'
import axios from 'axios'
import PowerPack from './PowerPack.jsx'
import PowerLevels from './PowerLevels.jsx'
import FootprintCard from './FootprintCard.jsx'
import SetupWizard from './SetupWizard.jsx'
import LiteLlmSettings from './LiteLlmSettings.jsx'
import { refreshHardware } from '../stores/hardware.js'
import { isPro } from '../stores/edition.js'
import ModelExplorer from './ModelExplorer.jsx'
import EmbeddingsLibrary from './EmbeddingsLibrary.jsx'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'
import InfoButton from './InfoButton.jsx'
import ModelReliability, { ModelClassBadge } from './ModelReliability.jsx'
import { agrupar, CLASS_KEY } from '../lib/modelClass.js'

// Traduce los campos del especialista si hay clave i18n (p. ej. generalist).
function specField(spec, field, fallback) {
  const key = `spec.${spec?.id}.${field}`
  const v = t(key)
  return v === key ? (fallback || '') : v
}

export default function ModelsPanel() {
  const [view, setView]                 = createSignal('specialists')  // specialists | explore
  const [packNeeded] = createResource(() => view() === 'explore', async () => { try { return (await axios.get('/api/power/pack')).data } catch { return { show: true } } })
  const [specialists, setSpecialists]   = createSignal([])
  const [ollamaModels, setOllamaModels] = createSignal([])
  const [ollamaOnline, setOllamaOnline] = createSignal(false)
  const [classes, setClasses]           = createSignal({})      // BANCO-RAPIDO-CLASES: clase por modelo (GET /api/models/ollama)
  const [busy, setBusy]                 = createSignal(null)
  const [msg, setMsg]                   = createSignal({})
  const [adding, setAdding]             = createSignal(false)

  createEffect(() => { if (isPro()) void loadData() })

  async function loadData() {
    try {
      const [specs, ollama] = await Promise.allSettled([
        axios.get('/api/models').then(r => r.data),
        axios.get('/api/models/ollama').then(r => r.data),
      ])
      if (specs.status === 'fulfilled') setSpecialists(specs.value.specialists || [])
      if (ollama.status === 'fulfilled') {
        setOllamaModels(ollama.value.models || [])
        setClasses(ollama.value.classes || {})
        setOllamaOnline(ollama.value.reachable !== false && (ollama.value.models || []).length >= 0)
        setOllamaOnline(ollama.value.reachable ?? true)
      }
    } catch (e) {
      console.error(e)
    }
    refreshHardware()
  }

  async function setModel(specId, modelName, active) {
    setBusy(specId)
    setMsg(m => ({ ...m, [specId]: null }))
    // Modelo que estaba asignado antes (para descargarlo si cambia o se desactiva)
    const prev = (specialists().find(s => s.id === specId) || {}).model_name
    try {
      await axios.put(`/api/models/${specId}`, { model_name: modelName, active })
      // Al DESACTIVAR, o al CAMBIAR de modelo, apagamos el anterior de la VRAM
      // (no debe quedarse caliente). El nuevo se cargará al primer uso.
      const toUnload = !active ? prev : (prev && prev !== modelName ? prev : null)
      if (toUnload) {
        try { await axios.post('/api/models/unload', { models: [toUnload] }) } catch { /* carga de fondo: un fallo puntual no debe molestar al usuario */ }
      }
      toast.success(active ? t('mp.applied') : t('mp.deactivated'))
      await loadData()
    } catch (e) {
      const detail = errorMessage(e)
      setMsg(m => ({ ...m, [specId]: { kind: 'error', text: detail } }))
    } finally {
      setBusy(null)
    }
  }

  // En Lite el producto es UNA sola IA (el generalista) que escala de potencia.
  // Los demás especialistas son la orquestación multi-IA de Pro.
  const visibleSpecs = () => isPro() ? specialists() : specialists().filter(s => s.id === 'generalist')
  const active   = () => visibleSpecs().filter(s => s.active)
  const inactive = () => visibleSpecs().filter(s => !s.active)

  return (
    <div class="panel-page">
      <div class="panel-page-header">
        <div>
          <div class="modelspanel-div-display-0"><div class="panel-page-title">{t('ui2.ai_models')}</div><InfoButton title={t('ui2.ai_models')} intro={t('info.mdl.intro')} tip={t('info.mdl.tip')} items={[
            { h: t('info.mdl.1h'), d: t('info.mdl.1d') },
            { h: t('info.mdl.2h'), d: t('info.mdl.2d') },
            { h: t('info.mdl.3h'), d: t('info.mdl.3d') },
            { h: t('info.mdl.4h'), d: t('info.mdl.4d') },
          ]} /></div>
          <div class="panel-page-sub">{isPro() ? t('mdl.activate') : t('llm.sub_lite')}</div>
        </div>
      </div>

      {/* Pestañas: Especialistas | Explorar modelos */}
      <div class="mac-seg" role="tablist" aria-label={tp('pmn.tabs_models')} style={`--n:3;--i:${['specialists', 'explore', 'embeddings'].indexOf(view())}`}>
        <span class="mac-seg-thumb" aria-hidden="true" />
        <button id={`mdl-tab-${'specialists'}`} aria-controls="mdl-panel" role="tab" tabindex={view() === 'specialists' ? 0 : -1} aria-selected={view() === 'specialists'} classList={{ on: view() === 'specialists' }} onClick={() => setView('specialists')}>{t('mdl.tab_specialists')}</button>
        <button id={`mdl-tab-${'explore'}`} aria-controls="mdl-panel" role="tab" tabindex={view() === 'explore' ? 0 : -1} aria-selected={view() === 'explore'} classList={{ on: view() === 'explore' }} onClick={() => setView('explore')}>{t('mdl.tab_explore')}</button>
        <button id={`mdl-tab-${'embeddings'}`} aria-controls="mdl-panel" role="tab" tabindex={view() === 'embeddings' ? 0 : -1} aria-selected={view() === 'embeddings'} classList={{ on: view() === 'embeddings' }} onClick={() => setView('embeddings')}>{t('mdl.tab_embeddings')}</button>
      </div>

      <div role="tabpanel" id="mdl-panel" aria-labelledby={`mdl-tab-${view()}`} tabindex="0">
      <Show when={view() === 'explore'}>
        {/* UX-012: el pack recomendado, solo al principio de la Biblioteca y solo si falta cubrir algún nivel */}
        <Show when={packNeeded()?.show}><PowerPack /></Show>
        <ModelExplorer />
      </Show>

      <Show when={view() === 'embeddings'}>
        <EmbeddingsLibrary />
      </Show>

      {/* 13-dic: en Lite, «Niveles» es solo un LLM por nivel de potencia (auto según el equipo) */}
      <Show when={view() === 'specialists' && !isPro()}><LiteLlmSettings /></Show>
      <Show when={view() === 'specialists' && isPro()}>
      <Show when={active()[0]?.id}><PowerLevels specId={active()[0].id} /></Show>
      <FootprintCard />
      <SetupWizard />
      {/* Estado Ollama */}
      <Show when={!ollamaOnline()}>
        <StateBlocked variant="banner" title={t('mdl.ollama_down')}>
          {t('mdl.install_ollama')}<code class="modelspanel-code-font-family-1">ollama pull qwen3.5:4b</code>
        </StateBlocked>
      </Show>

      <Show when={ollamaOnline()}>
        <div class="banner banner-ok">
          <span class="modelspanel-span-font-size-2">✓</span>
          <div class="modelspanel-div-font-size-3">
            <strong>{t('ui2.ollama_connected')}</strong> · {ollamaModels().length} {t('mdl.models_available')}
            <Show when={ollamaModels().length > 0}>
              <For each={agrupar(ollamaModels().map(m => typeof m === 'string' ? m : m.name), classes())}>
                {(g) => <div class="mc-group"><ModelClassBadge cls={g.cls} /> <span class="ias-hint">{g.names.join(', ')}</span></div>}
              </For>
            </Show>
          </div>
        </div>
      </Show>

      {/* IAs ACTIVAS */}
      <div class="modelspanel-div-margin-bottom-4">
        <span class="modelspanel-span-width-5" />
        <span class="modelspanel-span-font-size-6">{isPro() ? t('mdl.ais_active') : t('mdl.your_ai')}</span>
        <span class="modelspanel-span-font-size-7">{active().length}</span>
      </div>

      <Show when={active().length > 0} fallback={
        <StateEmpty variant="card" title={isPro() ? t('mdl.none_active') : t('mdl.your_ai_inactive')}
          cause={isPro() ? t('mdl.activate_hint') : t('mp.assign_model_hint')} />
      }>
        <For each={active()}>
          {(s) => <SpecCard spec={s} ollamaModels={ollamaModels} ollamaOnline={ollamaOnline} classes={classes}
                            busy={busy()===s.id} msg={msg()[s.id]}
                            onActivate={(model) => setModel(s.id, model, true)}
                            onDeactivate={() => setModel(s.id, s.model_name, false)} />}
        </For>
      </Show>

      {/* IAs DISPONIBLES (inactivas) */}
      <div class="modelspanel-div-margin-bottom-8">
        <span class="modelspanel-span-font-size-9">{isPro() ? t('mdl.available_activate') : t('mdl.your_ai_unactivated')}</span>
        <span class="modelspanel-span-font-size-7">{inactive().length}</span>
      </div>

      <div class="stagger modelspanel-div-display-10" >
      <For each={inactive()}>
        {(s) => <SpecCard spec={s} ollamaModels={ollamaModels} ollamaOnline={ollamaOnline} classes={classes}
                          busy={busy()===s.id} msg={msg()[s.id]}
                          onActivate={(model) => setModel(s.id, model, true)}
                          onDeactivate={() => setModel(s.id, s.model_name, false)} />}
      </For>
      </div>
      </Show>
      </div>
    </div>
  )
}

// ── Tarjeta de especialista ────────────────────────────────────────────────
function SpecCard(props) {
  const s = () => props.spec
  const [selectedModel, setSelectedModel] = createSignal(s().model_name)
  const [autoTier, setAutoTier] = createSignal(null)   // tier detectado en vivo
  const [detecting, setDetecting] = createSignal(false)

  // Cuando cambia el modelo seleccionado, detecta su tier automáticamente
  async function detectTier(modelName) {
    if (!modelName || modelName === 'PENDIENTE_CONFIGURAR') { setAutoTier(null); return }
    setDetecting(true)
    try {
      const r = await axios.post('/api/models/auto-classify', { model_name: modelName })
      setAutoTier(r.data)
    } catch (e) { setAutoTier(null) }
    setDetecting(false)
  }

  // Detecta al montar y cada vez que cambia la selección
  // El modelo guardado puede haberse borrado o no existir: se muestra uno realmente instalado en vez de «no descargado».
  createEffect(() => {
    const list = modelList()
    if (list.length && selectedModel() && !list.includes(selectedModel())) { setSelectedModel(list[0]); detectTier(list[0]) }
  })
  onMount(() => { detectTier(selectedModel()); loadRole() })
  function onModelChange(v) {
    setSelectedModel(v)
    detectTier(v)
  }

  // ── Rol/topic personalizado (especialización) ──
  const [showRole, setShowRole]       = createSignal(false)
  const [topic, setTopic]             = createSignal('')
  const [instructions, setInstructions] = createSignal('')
  const [roleSaved, setRoleSaved]     = createSignal(false)
  const [savedTopic, setSavedTopic]   = createSignal('')

  async function loadRole() {
    try {
      const r = await axios.get(`/api/models/role/${s().id}`)
      if (r.data.role) {
        setTopic(r.data.role.topic || '')
        setInstructions(r.data.role.instructions || '')
        setSavedTopic(r.data.role.topic || '')
      }
    } catch (e) {}
  }

  async function saveRole() {
    if (!topic().trim()) return
    try {
      await axios.put(`/api/models/role/${s().id}`, { topic: topic(), instructions: instructions() })
      setSavedTopic(topic())
      setRoleSaved(true)
      setTimeout(() => setRoleSaved(false), 2500)
    } catch (e) {}
  }

  async function clearRole() {
    try {
      await axios.delete(`/api/models/role/${s().id}`)
      setTopic(''); setInstructions(''); setSavedTopic('')
    } catch (e) {}
  }

  // ── Hornear identidad + topic en el modelo ──
  const [baking, setBaking]           = createSignal(false)
  const [bakedVariant, setBakedVariant] = createSignal('')

  async function bakeSpecialized() {
    setBaking(true)
    setBakedVariant('')
    try {
      const r = await axios.post('/api/models/bake-identity', {
        model_name: selectedModel(),
        topic: topic(),
        instructions: instructions(),
      })
      setBakedVariant(r.data.variant)
    } catch (e) {}
    setBaking(false)
  }

  const TIER_COLOR = { 1: 'var(--green)', 2: 'var(--blue)', 3: 'var(--purple)', 4: 'var(--pink)' }

  const ICONS = {
    'software-engineering': <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>,
    'generalist':           <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5M17.5 17.5L19 19M19 5l-1.5 1.5M6.5 17.5L5 19"/></svg>,
    'it-ops':               <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>,
    'technical-writer':     <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>,
    'verifier':             <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/></svg>,
    'summarizer':           <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><line x1="4" y1="6" x2="20" y2="6"/><line x1="4" y1="12" x2="20" y2="12"/><line x1="4" y1="18" x2="14" y2="18"/></svg>,
  }
  const fallbackIcon = <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/></svg>
  const modelList = () => props.ollamaModels().map(m => typeof m === 'string' ? m : m.name).filter(n => !/embed|bge|nomic|minilm|e5-|rerank/i.test(n))

  return (
    <div class="card fade-up lift" data-view="modelspanel-0" style={`--modelspanel-0-border-color:${s().active ? 'rgba(52,211,153,0.25)' : 'var(--glass-border)'}`}>
      <div class="modelspanel-div-display-11">
        {/* Icono */}
        <div class="app-icon" data-view="modelspanel-1" style={`--modelspanel-1-color:${s().active?'var(--green)':'var(--text-3)'}`}>
          {ICONS[s().id] || fallbackIcon}
        </div>

        {/* Info */}
        <div class="modelspanel-div-flex-12">
          <div class="modelspanel-div-display-13">
            <span class="modelspanel-span-font-size-14">{specField(s(), "name", s().name)}</span>
            <span data-view="modelspanel-2" style={`--modelspanel-2-background:${s().active?'rgba(52,211,153,0.15)':'var(--chip-surface)'};--modelspanel-2-color:${s().active?'var(--green)':'var(--text-3)'}`}>
              {s().active ? t('mdl.active') : t('mdl.inactive')}
            </span>
          </div>
          <div class="modelspanel-div-font-size-15">{specField(s(), "desc", s().description || s().domain)}</div>

          {/* Campos de info — el Tier ahora se detecta en vivo */}
          <div class="modelspanel-div-display-16">
            <InfoField label={t("mdl.speciality")} value={specField(s(), "domain", s().domain) || '—'} />
            <InfoField label={t("mdl.vram_est")} value={autoTier() ? `${autoTier().vram_estimated_gb} GB` : `${(s().vram_required_gb || 0).toFixed(1)} GB`} />
            <div class="modelspanel-div-padding-17">
              <div class="modelspanel-div-font-size-18">{t('mdl.tier_auto')}</div>
              <div data-layout="modelspanel-div-font-size-19" class={detecting() ? '' : 'anim-spring'}>
                <Show when={!detecting()} fallback={<span class="modelspanel-span-color-20">{t('mp.detecting')}</span>}>
                  <Show when={autoTier()} fallback={<span class="modelspanel-span-color-20">—</span>}>
                    <span data-view="modelspanel-3" style={`--modelspanel-3-color:${TIER_COLOR[autoTier().tier]}`}>{autoTier().tier_name}</span>
                  </Show>
                </Show>
              </div>
            </div>
          </div>

          {/* Selector de modelo + acción */}
          <Show when={props.ollamaOnline()} fallback={
            <div class="modelspanel-div-font-size-21">{t('mdl.connect_ollama')}</div>
          }>
            <div class="modelspanel-div-display-22">
              <select
                class="g-input modelspanel-select-flex-23"
                value={selectedModel()}
                onChange={e => onModelChange(e.target.value)}
                
              >
                <Show when={!modelList().includes(selectedModel())}>
                  <option value={selectedModel()}>{selectedModel()} {t17('models.not_downloaded_ui')}</option>
                </Show>
                <For each={agrupar(modelList(), props.classes?.() || {})}>
                  {(g) => <optgroup label={t(CLASS_KEY[g.cls])}><For each={g.names}>{(m) => <option value={m}>{m}</option>}</For></optgroup>}
                </For>
              </select>

              <Show when={!s().active} fallback={
                <button class="btn btn-danger" onClick={props.onDeactivate} disabled={props.busy}>
                  {props.busy ? <span class="spin" /> : t('mdl.deactivate')}
                </button>
              }>
                <button class="btn btn-primary" onClick={() => props.onActivate(selectedModel())} disabled={props.busy}>
                  {props.busy ? <span class="spin" /> : 'Activar'}
                </button>
              </Show>
            </div>
            <ModelReliability model={s().active ? selectedModel() : ''} stopFor={selectedModel()} />
            <Show when={props.msg}>
              <div role="status" data-view="modelspanel-4" style={`--modelspanel-4-color:${props.msg.kind === 'error' ? 'var(--red)' : 'var(--green)'}`}>{props.msg.text}</div>
            </Show>

            <Show when={isPro()}>
            {/* ── Especialización: asignar topic ── */}
            <div class="modelspanel-div-margin-top-24">
              <button onClick={() => setShowRole(!showRole())}
                class="modelspanel-button-display-25">
                <span data-view="modelspanel-5" style={`--modelspanel-5-transform:rotate(${showRole()?'90':'0'}deg)`}>▸</span>
                {t('mdl.specialize_topic')}
                <Show when={savedTopic()}>
                  <span class="ios-tag modelspanel-span-background-26" >{savedTopic()}</span>
                </Show>
              </button>

              <Show when={showRole()}>
                <div class="anim-slide modelspanel-div-margin-top-27" >
                  <div>
                    <label class="modelspanel-label-font-size-28">{t('mdl.topic_domain')}</label>
                    <input class="g-input modelspanel-input-width-29" value={topic()} onInput={e => setTopic(e.target.value)}
                      placeholder={t('mdl.ph_topic')}
                       />
                  </div>
                  <div>
                    <label class="modelspanel-label-font-size-28">{t('mdl.specific_instr')}</label>
                    <textarea class="g-input modelspanel-textarea-width-30" value={instructions()} onInput={e => setInstructions(e.target.value)}
                      placeholder={t('mdl.ph_instr')}
                       />
                  </div>
                  <div class="modelspanel-div-display-31">
                    <button class="btn btn-primary modelspanel-button-font-size-32"  onClick={saveRole} disabled={!topic().trim()}>
                      {t17('models.save_specialization_ui')}
                    </button>
                    <Show when={savedTopic()}>
                      <button class="btn btn-ghost modelspanel-button-font-size-33"  onClick={clearRole}>{t('mdl.remove')}</button>
                    </Show>
                    <Show when={roleSaved()}>
                      <span class="anim-spring modelspanel-span-font-size-34" >✓ {t('mp.saved')}</span>
                    </Show>
                  </div>

                  {/* Hornear la especialización en el modelo (Modelfile) */}
                  <Show when={savedTopic() && props.ollamaOnline()}>
                    <div class="modelspanel-div-margin-top-35">
                      <button class="btn btn-glass modelspanel-button-font-size-32" 
                        disabled={baking()}
                        onClick={bakeSpecialized}
                        title={t('mdl.variant_hint')}>
                        <Show when={!baking()} fallback={<><span class="spin" /> {t('mp.baking')}</>}>⚙ {t('mdl.record_spec')}</Show>
                      </button>
                      <Show when={bakedVariant()}>
                        <div class="ios-note ios-note-ok anim-spring modelspanel-div-margin-top-36" >
                          {t17('models.variant_created_ui')} <b class="modelspanel-b-font-family-37">{bakedVariant()}</b>{t17('models.once_ready_select_it_ui')}
                        </div>
                      </Show>
                      <div class="modelspanel-div-font-size-38">
                        {t17('models.saving_applies_instructions_immediately_ui')}
                      </div>
                    </div>
                  </Show>
                  <div class="modelspanel-div-font-size-39">
                    {t('mdl.topic_applies')}
                  </div>
                </div>
              </Show>
            </div>
            </Show>
          </Show>
        </div>
      </div>
    </div>
  )
}

function InfoField(props) {
  return (
    <div class="modelspanel-div-padding-17">
      <div class="modelspanel-div-font-size-18">{props.label}</div>
      <div class="modelspanel-div-font-size-40">{props.value}</div>
    </div>
  )
}
