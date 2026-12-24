import { attachPanel } from '../services/panel16.js'
/**
 * SysIndicator.jsx — 13-dic: una sola luz de estado (la de ModelStatus dentro del popover); el tipo de equipo se cambia en Configuración → General.
 * Icono del equipo (según el tipo de máquina) con un punto de estado, y un popover con lo esencial.
 * Solo consulta /api/system/sample al montarse, al enfocar la ventana y mientras el popover está abierto (cada 2 s).
 */
import { createSignal, createMemo, createEffect, createUniqueId, onMount, onCleanup, Show } from 'solid-js'
import axios from 'axios'
import { chassisOverride } from '../stores/settings.js'
import { statusOf } from '../services/sysstream.js'
import { forcedModel } from '../stores/activeModel.js'
import { t } from '../stores/i18n.js'
import ModelStatus from './ModelStatus.jsx'

export const KINDS = ['laptop', 'tower', 'aio', 'minipc', 'server', 'generic']

export function DeviceIcon(props) {
  const k = () => props.kind
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <Show when={k() === 'laptop'}><rect x="5" y="5" width="14" height="10" rx="1.5" /><path d="M2.5 19h19l-1.6-4H4.1z" /></Show>
      <Show when={k() === 'tower'}><rect x="7" y="3" width="10" height="18" rx="1.8" /><path d="M10 7h4M10 10h4" /><circle cx="12" cy="17" r="1" /></Show>
      <Show when={k() === 'aio'}><rect x="3" y="4" width="18" height="12" rx="1.8" /><path d="M9 20h6M12 16v4" /></Show>
      <Show when={k() === 'minipc'}><rect x="4" y="9" width="16" height="7" rx="1.8" /><circle cx="8" cy="12.5" r=".8" /><path d="M12 12.5h5" /></Show>
      <Show when={k() === 'server'}><rect x="4" y="4" width="16" height="6" rx="1.4" /><rect x="4" y="13" width="16" height="6" rx="1.4" /><circle cx="8" cy="7" r=".8" /><circle cx="8" cy="16" r=".8" /></Show>
      <Show when={!KINDS.slice(0, 5).includes(k())}><rect x="3" y="5" width="18" height="11" rx="1.8" /><path d="M8 20h8M12 16v4" /></Show>
    </svg>
  )
}

const Bar = (p) => (
  <div class="sm-mini" role="img" aria-label={`${p.label} ${p.v == null ? '—' : Math.round(p.v) + ' %'}`}>
    <span class="sm-mini-l">{p.label}</span>
    <span class="sm-mini-t"><span class="sm-mini-f" classList={{ hi: (p.v || 0) >= 90 }} style={{ width: `${Math.min(100, p.v || 0)}%` }} /></span>
    <span class="sm-mini-v">{p.v == null ? '—' : `${Math.round(p.v)} %`}</span>
  </div>
)

export default function SysIndicator(props) {
  const [detected, setDetected] = createSignal('generic')
  const [snap, setSnap] = createSignal(null)       // { sample, ollama }
  const [open, setOpen] = createSignal(false)
  let timer = null, trigger, panel
  const heading = createUniqueId()
  const kind = () => (KINDS.includes(chassisOverride()) ? chassisOverride() : detected())
  // 13-dic: una sola lectura del estado. «Sin modelo cargado» no es un aviso (Lite carga el modelo al usarlo), así que el
  // punto del icono coincide con «Modelo listo» del popover: rojo si Ollama no responde, ámbar solo con avisos reales.
  const state = createMemo(() => {
    const o = snap()?.ollama
    if (!o || !o.reachable) return 'red'
    return statusOf({ ...o, models: (o.models || []).length ? o.models : [{}] }, snap()?.sample?.alerts)
  })

  async function poll() {
    try { setSnap((await axios.get('/api/system/sample')).data) } catch { setSnap(null) }
  }
  onMount(() => {
    axios.get('/api/system/info').then(r=>setDetected(r.data?.machine?.kind || 'generic')).catch(()=>{})
    poll()
    const onFocus = () => { if (!document.hidden) poll() }
    window.addEventListener('focus', onFocus)
    onCleanup(() => { window.removeEventListener('focus', onFocus); clearInterval(timer) })
  })
  createEffect(() => {
    if (open()) onCleanup(attachPanel(trigger,panel,close,{placement:'bottom-end'}))
  })
  function toggle() { open() ? close() : (setOpen(true), poll(), timer = setInterval(() => !document.hidden && poll(), 2000)) }
  function close() { setOpen(false); clearInterval(timer) }

  const s = () => snap()?.sample
  const gpu = () => s()?.gpus?.[0]
  const label = () => t('sm.kind_' + kind())
  const stateText = () => t(state() === 'green' ? 'sm.st_ok' : state() === 'amber' ? 'sm.st_idle' : 'sm.st_off')
  // MOD-04: el estado del modelo lo cuenta un único componente (ModelStatus); aquí solo el modelo forzado en «AI power»

  return (
    <div class="sm-ind">
      <button ref={trigger} class="sm-ind-btn" aria-haspopup="dialog" aria-expanded={open()} aria-label={`${t('sm.ind_aria')}: ${label()} · ${stateText()}`} title={t('top.system')} onClick={toggle}>
        <DeviceIcon kind={kind()} />
        <span class={`sm-dot sm-dot-${state()}`} />
      </button>
      <Show when={open()}>
        <div ref={panel} class="sm-pop" role="dialog" aria-labelledby={heading} tabindex="-1">
          <div class="sm-pop-head">
            <DeviceIcon kind={kind()} />
            <div>
              <b id={heading}>{label()}</b>
            </div>
          </div>
          <div class="sm-pop-bars">
            <Bar label="CPU" v={s()?.cpu?.total_pct} />
            <Bar label="RAM" v={s()?.mem?.used_pct} />
            <Show when={gpu()?.vram_pct != null}><Bar label="VRAM" v={gpu().vram_pct} /></Show>
          </div>
          <div class="sm-pop-ollama"><ModelStatus model={forcedModel() || ''} poll={false} /></div>
          <button class="btn btn-glass sm-pop-go" onClick={() => { close(); props.onOpen?.() }}>{t('sm.view')}</button>
        </div>
      </Show>
    </div>
  )
}
