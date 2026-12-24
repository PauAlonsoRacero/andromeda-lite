import { toast } from './Toaster.jsx'
import OrbitIcon from './OrbitIcon.jsx'
/**
 * LiteLlmSettings.jsx — 13-dic: Configuración → Modelos de IA → Niveles, en Lite.
 * Una sola IA que escala de potencia: un LLM por nivel (rápido · equilibrado · potente · máximo), elegido
 * automáticamente según el equipo detectado; el usuario puede fijar uno a mano por nivel o volver a Automático.
 * Sin ningún LLM instalado se ofrece el pack de potencia (descarga lo recomendado para este equipo).
 */
import { createSignal, onMount, onCleanup, For, Show } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { LEVELS, optionsFor, reasonKey, tiersText } from '../services/powerlevels.js'
import PowerPack from './PowerPack.jsx'

const SPEC = 'generalist'
const LEVEL_KEY = { low: 'ux.power.low', mid: 'ux.power.mid', high: 'ux.power.high', ultra: 'ux.power.ultra' }
export default function LiteLlmSettings() {
  const [d, setData] = createSignal({})
  let request
  // Los niveles son independientes del inventario y de la detección del equipo.
  function refetch() {
    request?.abort()
    request = new AbortController()
    const { signal } = request
    const update = patch => {
      if (!signal.aborted) setData(prev => ({ ...prev, ...patch }))
    }
    const read = url => axios.get(url, { signal }).then(r => r.data).catch(() => null)
    update({ failed: false })
    read('/api/system/info').then(info => update({ info }))
    read('/api/models').then(data => update({ gen: data?.specialists?.find(s => s.id === SPEC) }))
    read('/api/models/ollama').then(data => update({ reachable: !!data && data.reachable !== false }))
    return read(`/api/power/levels/${SPEC}`).then(data => update({
      levels: data?.levels, vram: data?.vram_total_gb, failed: !data?.levels,
    }))
  }
  onMount(() => { void refetch() })
  onCleanup(() => request?.abort())
  const [busy, setBusy] = createSignal('')
  const [err, setErr] = createSignal({})
  const [note, setNote] = createSignal('')

  const installedLlms = () => {
    const L = d()?.levels
    if (!L) return []
    const s = new Set()
    for (const lv of LEVELS) for (const c of [...(L[lv]?.candidates || []), ...(L[lv]?.rejected || [])]) s.add(c.model)
    return [...s]
  }
  const hw = () => {
    const i = d()?.info
    if (!i) return ''
    const parts = [t('sm.kind_' + (i.machine?.kind || 'generic'))]
    if (i.ram_total_gb) parts.push(`${i.ram_total_gb} GB RAM`)
    if (i.gpus?.length) parts.push(i.gpus.map((g) => g.name).join(', '))
    else if (d()?.vram) parts.push(`${d().vram} GB ${t('llm.for_ai')}`)
    return parts.join(' · ')
  }
  const anyManual = () => LEVELS.some((lv) => d()?.levels?.[lv]?.manual)

  async function choose(lv, model) {
    setBusy(lv); setErr((e) => ({ ...e, [lv]: '' })); setNote('')
    try {
      if (model) await axios.put(`/api/power/levels/${SPEC}/${lv}`, { model })
      else await axios.delete(`/api/power/levels/${SPEC}/${lv}`)
      await refetch()
    } catch (e) {
      setErr((x) => ({ ...x, [lv]: t(reasonKey(e?.response?.data?.reason)) }))
    } finally { setBusy('') }
  }
  async function autoAll() {
    setBusy('all'); setNote('')
    try {
      for (const lv of LEVELS) if (d()?.levels?.[lv]?.manual) await axios.delete(`/api/power/levels/${SPEC}/${lv}`)
      await refetch(); setNote(''); toast.success(t('llm.auto_done'))
    } catch { setNote(t('ux.power.r_other')) } finally { setBusy('') }
  }
  async function activate() {
    const m = installedLlms()[0]
    if (!m) return
    setBusy('activate')
    try { await axios.put(`/api/models/${SPEC}`, { model_name: m, active: true }); await refetch() } catch { setNote(t('ux.power.r_other')) } finally { setBusy('') }
  }

  return (
    <div class="llm-lite">
      <Show when={!d().failed || d().reachable === false} fallback={
        <div class="llm-empty" role="alert">{t('ux.power.r_other')}
          <button class="btn btn-glass" onClick={refetch}>{t('common.refresh')}</button>
        </div>}>
        <Show when={d().reachable !== false} fallback={
          <div class="llm-empty fade-in" role="status">
            <div class="llm-empty-title">{t('mdl.ollama_down')}</div>
            <div class="llm-empty-sub">{t('llm.ollama_down_d')}</div>
            <button class="btn btn-glass" onClick={refetch}>{t('common.refresh')}</button>
          </div>}>
          <Show when={!d().levels || installedLlms().length || d().reachable == null} fallback={
            <div class="llm-empty fade-in">
              <div class="llm-empty-title">{t('llm.none_title')}</div>
              <div class="llm-empty-sub">{t('llm.none_sub')}</div>
              <PowerPack />
            </div>}>

            <Show when={!installedLlms().length} fallback={<Show when={anyManual()}><button class="btn btn-glass btn-xs" disabled={!!busy()} onClick={autoAll}>{t('llm.auto_all')}</button></Show>}><details class="llm-more"><summary>{t('llm.your_mac')}</summary><div class="disclosure-grid"><div>
            <div class="set-row llm-hw">
              <div class="set-row-text">
                <div class="set-row-title">{hw() || '—'}</div>
                <div class="set-row-desc">{t('llm.hw_d')}</div>
              </div>
              <div class="set-row-ctl">
                <button class="btn btn-glass btn-xs" disabled={!anyManual() || !!busy()} onClick={autoAll}>{busy() === 'all' ? <span class="spin" /> : t('llm.auto_all')}</button>
              </div>
            </div>
            </div></div></details></Show>
            <Show when={note()}><div class="llm-note fade-in" role="status">{note()}</div></Show>

            <Show when={d().gen && !d().gen.active}>
              <div class="set-row llm-warn">
                <div class="set-row-text"><div class="set-row-title">{t('llm.inactive')}</div><div class="set-row-desc">{t('llm.inactive_d')}</div></div>
                <div class="set-row-ctl"><button class="btn btn-primary btn-xs" disabled={!!busy() || !installedLlms().length} onClick={activate}>{t('llm.activate')}</button></div>
              </div>
            </Show>

            <div class="set-cap u-my18-4">{t('llm.levels')}</div>
            <For each={LEVELS}>{(lv) => {
              const L = () => d().levels?.[lv] || {}
              return (
                <div class="set-row llm-level" classList={{ busy: busy() === lv }}>
                  <OrbitIcon level={lv} />
                  <div class="set-row-text">
                    <div class="set-row-title">{t(LEVEL_KEY[lv])} <span class="llm-tiers">{tiersText(L().allowed_tiers)}</span></div>
                    <div class="set-row-desc">
                      <Show when={err()[lv]} fallback={
                        <Show when={L().model || (L().candidates || []).length} fallback={<span class="llm-miss">{d().levels ? t('ux.power.none') : '…'}</span>}>
                          {L().manual ? t('llm.manual') : (L().model ? `${t('ux.power.auto')} · ${L().model}` : t('ux.power.auto'))}
                        </Show>}>
                        <span class="llm-miss" role="alert">{err()[lv]}</span>
                      </Show>
                    </div>
                  </div>
                  <div class="set-row-ctl">
                    <select class="mac-select" aria-label={t(LEVEL_KEY[lv])} disabled={!!busy() || !(L().candidates || []).length}
                      value={L().manual ? (L().model || '') : ''} onChange={(e) => choose(lv, e.currentTarget.value)}>
                      <For each={optionsFor(L())}>{(o) => <option value={o.value} selected={o.value === (L().manual ? L().model : '')}>{o.auto ? t('ux.power.auto') : o.label}</option>}</For>
                    </select>
                  </div>
                </div>
              )
            }}</For>
            <Show when={d().levels && LEVELS.some((lv) => !(d().levels?.[lv]?.candidates || []).length)}>
              <details class="llm-more">
                <summary>{t('llm.fill_missing')}</summary><div class="disclosure-grid"><div>
                <PowerPack />
              </div></div></details>
            </Show>
          </Show>
        </Show>
      </Show>
    </div>
  )
}
