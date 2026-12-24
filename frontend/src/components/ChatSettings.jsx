import { t as t17 } from './../stores/i18n.js'
import { boostLevel, setPowerBoost } from '../services/powerBoost.js'
import OrbitIcon from './OrbitIcon.jsx'
import PowerSlider from './PowerSlider.jsx'
/**
 * ChatSettings.jsx — Selector de IAs y potencia, rediseñado.
 *
 * Objetivo: que se entienda de un vistazo.
 *  - Arriba: cuántas IAs en paralelo (1–4) con su coste de VRAM.
 *  - Abajo: cada especialista con un punto de estado, su modelo resuelto,
 *    y un control de potencia compacto Auto · LOW · MID · HIGH · ULTRA.
 *  - Un único botón "Aplicar" cuando hay cambios.
 */
import { createSignal, onMount, For, Show } from 'solid-js'
import { hardware } from '../stores/hardware.js'
import { isPro } from '../stores/edition.js'
import axios from 'axios'
import { t } from '../stores/i18n.js'

const LEVELS = [
  { id: 'auto',  label: 'Auto',  hint: null },  // hint traducido en render: cs.lvl_auto_hint
  { id: 'low',   label: 'Low',   hint: '~6B'  },
  { id: 'mid',   label: 'Mid',   hint: '~14B' },
  { id: 'high',  label: 'High',  hint: '~32B' },
  { id: 'ultra', label: 'Ultra', hint: '~70B' },
]

const SPECIALISTS = [
  { id: 'software-engineering', label: 'SW Engineering' },
  { id: 'generalist',           label: 'Generalist' },
  { id: 'it-ops',               label: 'IT Ops' },
  { id: 'technical-writer',     label: 'Technical Writer' },
  { id: 'verifier',             label: 'Verifier' },
  { id: 'summarizer',           label: 'Summarizer' },
]

export default function ChatSettings(props) {
  const onChange = props.onChange
  const [maxParallel, setMaxParallel] = createSignal(null)    // null = auto
  const [levelOverrides, setLevelOverrides] = createSignal({})
  const [vramPlan, setVramPlan] = createSignal(null)
  const [levelData, setLevelData] = createSignal({})
  const [dirtyPro, setDirtyPro] = createSignal(false)

  onMount(async () => {
    try {
      const [planRes, ...levelRes] = await Promise.allSettled([
        axios.get('/api/health/vram-plan'),
        ...(isPro() ? SPECIALISTS : SPECIALISTS.filter(s => s.id === 'generalist')).map(s => axios.get(`/api/models/levels/${s.id}`).catch(() => null)),
      ])
      if (planRes.status === 'fulfilled') setVramPlan(planRes.value.data)
      const lvlMap = {}
      ;(isPro() ? SPECIALISTS : SPECIALISTS.filter(s => s.id === 'generalist')).forEach((s, i) => {
        const r = levelRes[i]
        if (r?.status === 'fulfilled' && r.value?.data) lvlMap[s.id] = r.value.data
      })
      setLevelData(lvlMap)
    } catch { /* carga de fondo: un fallo puntual no debe molestar al usuario */ }
  })

  function notify(newParallel, newLevels) {
    onChange?.({
      parallel_policy:   newParallel === null ? 'auto' : 'max_hardware',
      max_parallel:      newParallel,
      specialist_levels: newLevels,
    })
  }

  function resolvedModel(specId) {
    const ld = levelData()[specId]
    if (!ld) return '—'
    const ov = levelOverrides()[specId]
    const lvl = ov || ld.auto_level || ld.current_level || 'mid'
    const m = ld.levels?.[lvl]?.model_name
    if (m) return m
    for (const k of ['low','mid','high','ultra']) {
      if (ld.levels?.[k]?.model_name) return ld.levels[k].model_name
    }
    return '—'
  }


  const manualLevels = LEVELS.slice(1)
  const [chosen, setChosen] = createSignal(props.level || 'auto')
  const [saving, setSaving] = createSignal(false)
  const [failure, setFailure] = createSignal(false)
  const info = id => levelData().generalist?.levels?.[id]
  const valid = id => !!props.forceModel || (!!info(id)?.model_name && levelAvailable('generalist', id))
  const current = () => props.forceModel ? boostLevel(props.forceModel) || 'auto'
    : chosen() === 'auto' ? levelData().generalist?.active_level : chosen()
  function pickPower(id) {
    if (!props.forceModel) return pickLevel(id)
    setPowerBoost(id === 'auto' ? null : {model:props.forceModel,level:id})
  }
  // Nivel que se enseña: el elegido o, en automático, el que usaría ahora mismo el equipo.
  const position = () => {
    const at = manualLevels.findIndex(level => level.id === current())
    return at >= 0 ? at : Math.max(0, manualLevels.findIndex(level => level.id === levelData().generalist?.active_level))
  }
  const [hovering, setHovering] = createSignal(-1)          // nivel bajo el tirador mientras se arrastra
  const [picking, setPicking] = createSignal(false)         // lista de modelos abierta
  const modelName = () => props.forceModel || info(manualLevels[hovering()]?.id || current())?.model_name || resolvedModel('generalist')
  const isAuto = () => props.forceModel ? current() === 'auto' : chosen() === 'auto'
  const chooseModel = (name) => { setPicking(false); void pickLevel('auto', name) }
  async function pickLevel(level, model = '') {
    if (saving()) return
    setSaving(true)
    setFailure(false)
    try {
      await axios.put('/api/models/levels/generalist/force', { level: level === 'auto' ? null : level })
      setPowerBoost(null)
      setChosen(level)
      props.setForceModel?.(model)
      notify(null, level === 'auto' ? {} : { generalist: level })
    } catch {
      setFailure(true)
    } finally {
      setSaving(false)
    }
  }

  function setN(n) {
    setMaxParallel(n === maxParallel() ? null : n)
    setDirtyPro(true)
  }
  function setLevel(specId, level) {
    const next = { ...levelOverrides(), [specId]: level === 'auto' ? undefined : level }
    Object.keys(next).forEach(k => next[k] === undefined && delete next[k])
    setLevelOverrides(next)
    setDirtyPro(true)
    // En Lite no hay botón "Aplicar": el cambio de potencia surte efecto al instante.
  }
  function applyChanges() {
    notify(maxParallel(), levelOverrides())
    setDirtyPro(false)
    props.onApplied?.()
  }
  function resetAll() {
    setMaxParallel(null)
    setLevelOverrides({})
    setDirtyPro(true)
  }

  const vram = () => vramPlan()?.vram_free_gb ?? null
  const hwTier = () => hardware()?.max_tier ?? 1
  const hwMaxParallel = () => vramPlan()?.max_parallel_policy ?? hardware()?.max_tier ?? 1
  const nFits = (n) => {
    const plan = vramPlan()?.plans?.[String(n)]
    if (!plan) return n <= (hardware()?.max_tier ?? 1)
    return plan.feasible
  }
  const levelAvailable = (specId, lvl) => {
    if (lvl === 'auto') return true
    const ld = levelData()[specId]
    // Si aún no tenemos datos del backend, permitimos el nivel (no bloqueamos al usuario).
    if (!ld?.levels?.[lvl]) return true
    return ld.levels[lvl].available !== false && ld.levels[lvl].installed !== false
  }
  const specActive = (specId) => {
    const ld = levelData()[specId]
    return ld ? (ld.active !== false) : true
  }

  return (
    <div class="ias-config">

      {/* ── LITE: potencia con las IAs que de verdad tienes instaladas ── */}
      <Show when={!isPro()}>
        <div class="power-choice">
          <div class="power-head">
            <button type="button" class="power-auto" disabled={saving()} aria-pressed={isAuto()} data-testid="power-auto"
              title={`Auto · ${t('cs.lvl_auto_hint')}`} aria-label={`Auto · ${t('cs.lvl_auto_hint')}`}
              onClick={() => pickPower('auto')}><OrbitIcon level="auto" /></button>
            <button type="button" class="power-model" aria-expanded={picking()} data-testid="power-model" onClick={() => setPicking(v => !v)}>
              <span aria-live="polite">{modelName()}</span>
              <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 4.5 6 7.5l3-3"/></svg>
            </button>
          </div>
          <PowerSlider value={position()} levels={manualLevels.map(level => ({ id: level.id, label: t('cs.lvl_' + level.id) }))}
            valid={id => valid(id)} hint={id => valid(id) ? '' : t(info(id)?.model_name && info(id).installed !== false ? 'cs.lvl_na_hw' : 'cs.lvl_not_installed')} disabled={saving()} label={t('chat.power_title')}
            onHover={setHovering} onPick={id => void pickPower(id)} />
          <div class="power-models" classList={{ open: picking() }} inert={!picking()}><div>
            <For each={['', ...(props.ollamaModels || [])]}>{name =>
              <button type="button" disabled={saving()} aria-pressed={(props.forceModel || '') === name} onClick={() => chooseModel(name)}>
                <span>{name || `Auto · ${t('cs.lvl_auto_hint')}`}</span>
              </button>}</For>
          </div></div>
          <Show when={failure()}><span role="alert">{t('err.generic')}</span></Show>
        </div>
      </Show>

      {/* ── PRO: orquestación multi-IA en paralelo ── */}
      <Show when={isPro()}>
      <div class="ias-block">
        <div class="ias-block-head">
          <span class="ias-block-title">{t('cs.parallel_title')}</span>
          <span class="ias-block-meta">
            <Show when={vram() !== null}>{vram().toFixed(1)} {t('cs.gb_free_short')}</Show>
          </span>
        </div>

        <div class="ias-parallel">
          <For each={[1,2,3,4]}>
            {(n) => {
              const active   = () => maxParallel() === n
              const isAuto   = () => maxParallel() === null
              const tooMany  = () => n > hwMaxParallel()
              const disabled = () => !nFits(n) || tooMany()
              const plan     = () => vramPlan()?.plans?.[String(n)]
              return (
                <button
                  class="ias-parallel-btn"
                  classList={{ active: active(), auto: isAuto(), disabled: disabled() }}
                  disabled={disabled()}
                  onClick={() => !disabled() && setN(n)}
                  title={
                    disabled()
                      ? (tooMany()
                          ? `Tu hardware (T${hwTier()}) admite máx. ${hwMaxParallel()} IAs`
                          : `Sin VRAM para ${n} IAs`)
                      : `Usar ${n} IA${n>1?'s':''}`
                  }
                >
                  <span class="ias-parallel-n">{n}</span>
                  <span class="ias-parallel-cap">
                    <Show when={plan()?.vram_needed_gb && !disabled()} fallback={n > 1 ? `${n} IAs` : '1 IA'}>
                      {plan().vram_needed_gb.toFixed(0)} GB
                    </Show>
                  </span>
                </button>
              )
            }}
          </For>
        </div>
        <div class="ias-hint">
          <Show when={maxParallel() === null} fallback={`Fijado a ${maxParallel()} IA${maxParallel()>1?'s':''}.`}>
            {t17('chatsettings.auto_selects_models_that_ui')}
          </Show>
        </div>
      </div>
      </Show>

      {/* ── Especialistas (solo Pro) ── */}
      <Show when={isPro()}>
      <div class="ias-block">
        <div class="ias-block-head">
          <span class="ias-block-title">{t('ui2.power_by_spec')}</span>
          <button class="ias-reset" onClick={resetAll}>{t('cs.reset')}</button>
        </div>

        <div class="ias-spec-list">
          <For each={SPECIALISTS}>
            {(spec) => {
              const override = () => levelOverrides()[spec.id] || 'auto'
              const active = () => specActive(spec.id)
              return (
                <div class="ias-spec" classList={{ inactive: !active() }}>
                  <div class="ias-spec-id">
                    <span class="ias-dot" classList={{ on: active() }} />
                    <div class="ias-spec-text">
                      <span class="ias-spec-name">{spec.label}</span>
                      <span class="ias-spec-model" title={resolvedModel(spec.id)}>{resolvedModel(spec.id)}</span>
                    </div>
                  </div>
                  <div class="ias-seg">
                    <For each={LEVELS}>
                      {(lvl) => {
                        const on = () => override() === lvl.id
                        const dis = () => !levelAvailable(spec.id, lvl.id)
                        return (
                          <button
                            class="ias-seg-btn"
                            classList={{ on: on(), dis: dis() }}
                            disabled={dis()}
                            onClick={() => !dis() && setLevel(spec.id, lvl.id)}
                            title={dis() ? `${lvl.label} no disponible en tu hardware` : `${lvl.label} · ${lvl.hint}`}
                          >
                            {lvl.label}
                          </button>
                        )
                      }}
                    </For>
                  </div>
                </div>
              )
            }}
          </For>
        </div>
        <div class="ias-hint ias-legend">
          <span class="ias-dot on" /> {t17('chatsettings.model_ready_ui')}
          <span class="ias-dot" style="margin-left:12px" /> {t17('chatsettings.not_downloaded_ui')}
        </div>
      </div>
      </Show>

      {/* ── Aplicar ── */}
      <Show when={isPro()}><div class="ias-foot">
        <Show when={dirtyPro()}><span class="ias-pending">{t('ui2.unsaved')}</span></Show>
        <button class="ias-apply" classList={{ ready: dirtyPro() }} disabled={!dirtyPro()} onClick={applyChanges}>
          {t('cs.apply')}
        </button>
      </div></Show>
    </div>
  )
}
