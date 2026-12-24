/**
 * ModelReliability.jsx — ficha de fiabilidad de herramientas del modelo (§4.16-3): «fiable / irregular / no», con prueba a demanda.
 * Datos: GET/POST /api/agent/reliability. Los umbrales son una propuesta aún sin calibrar con modelos reales.
 */
import { createSignal, createEffect, onCleanup, Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { CLASS_KEY, classOf } from '../lib/modelClass.js'
import ClassBadge from './ModelClassBadge.jsx'

const J = { 'Content-Type': 'application/json' }
const COLOR = { fiable: 'var(--green,#4ade80)', irregular: 'var(--amber,#fbbf24)', no: 'var(--red,#f87171)' }

// NEW-13: visión MEDIDA en este equipo (GET /api/vision/models, POST /api/vision/measure); sin medición = «no verificado».
function VisionStatus(props) {
  const [v, setV] = createSignal(null)
  const [busy, setBusy] = createSignal(false)
  async function load(model) {
    try {
      const j = await (await fetch('/api/vision/models')).json()
      if (model === props.model) setV((j.models || []).find(m => m.name === model) || null)
    } catch { setV(null) }
  }
  createEffect(() => { setV(null); if (props.model) load(props.model) })
  async function medir() {
    setBusy(true)
    try { await fetch('/api/vision/measure', { method: 'POST', headers: J, body: JSON.stringify({ model: props.model }) }) } catch { /* sin red */ }
    setBusy(false)
    load(props.model)
  }
  return (
    <Show when={v() && v().status !== 'not_declared'}>
      <div class="rel-vision">
        {t('rel.vision')}: {t('vis.' + v().status)}
        {' '}<button class="code-undo" disabled={busy()} onClick={medir}>{t('vis.measure')}</button>
      </div>
    </Show>
  )
}

// HARNESS-EVIDENCIA: etiqueta de herramientas MEDIDA (sonda + banco + capacidad declarada por Ollama), con origen y fecha.
const TL = { native_verified: 'tl.native', structured_verified: 'tl.structured', none: 'tl.none', unverified: 'tl.unverified' }
function fecha(v) {
  if (!v) return ''
  const d = typeof v === 'number' ? new Date(v * 1000) : new Date(v)
  return isNaN(d) ? '' : d.toLocaleDateString()
}
function origen(o) {
  if (o.k === 'declared') return t(o.tools ? 'tl.decl' : 'tl.nodecl')
  if (o.k === 'bench') {
    const modos = Object.entries(o.modes || {}).map(([m, v]) => `${m} ${Math.round((v.rate || 0) * 100)} %${v.n ? ` (n=${v.n})` : ''}`).join(', ')
    return `${t('tl.bench')}${modos ? ': ' + modos : ''}${fecha(o.date) ? ' · ' + fecha(o.date) : ''}`
  }
  if (o.k === 'probe') return `${t('tl.probe')}: ${t('rel.' + o.rating)}${fecha(o.date) ? ' · ' + fecha(o.date) : ''}`
  return ''
}
export function ToolsLabel(props) {
  const l = () => props.label
  return (
    <Show when={l() && TL[l().status]}>
      <div class="rel-tools-label">
        <b>{t(TL[l().status])}</b>
        <span class="ias-hint"> · {t('rel.mode')}: {l().mode} · {t('tl.src')}: {(l().origin || []).map(origen).filter(Boolean).join(' · ') || '—'}</span>
      </div>
    </Show>
  )
}

// BANCO-RAPIDO-CLASES: clase del modelo (adaptado / compatible / solo chat). `compact` = etiqueta corta (selector, listas).
// PERF-2: la etiqueta vive en ModelClassBadge.jsx (el selector del chat la importa de allí sin cargar este archivo).
export function ModelClassBadge(props) {
  return <ClassBadge {...props} />
}
function ModelClassInfo(props) {
  const k = () => props.info
  return (
    <Show when={k()?.class}>
      <div class="rel-class">
        <b>{t(CLASS_KEY[classOf({ x: k() }, 'x')])}</b>
        <span class="ias-hint"> · {k().reason || '—'}{fecha(k().date) ? ' · ' + fecha(k().date) : ''}</span>
        <Show when={k().expired}><div class="ias-hint">{t('mc.expired')}</div></Show>
        <Show when={k().class === 'solo_chat'}>
          <div class="ias-hint">{t('mc.chat_only_note')}<Show when={(k().suggestions || []).length}> {t('mc.suggest')}: {(k().suggestions || []).join(', ')}</Show></div>
        </Show>
        <Show when={k().class === 'compatible'}><div class="ias-hint">{t('mc.compat_note')}</div></Show>
        <Show when={k().verify}>
          <button class="btn btn-sm btn-ghost" disabled={props.busy} onClick={props.onVerify}>{props.busy ? t('mc.verifying') : t('mc.verify')}</button>
        </Show>
      </div>
    </Show>
  )
}

export default function ModelReliability(props) {
  const [state, setState] = createSignal({ status: 'none' })
  let timer
  const stop = () => { clearTimeout(timer); timer = null }
  onCleanup(stop)

  async function load(model) {
    stop()
    if (!model) { setState({ status: 'none' }); return }
    try {
      const j = await (await fetch(`/api/agent/reliability?model=${encodeURIComponent(model)}`)).json()
      if (model !== props.model) return                       // el usuario cambió de modelo mientras tanto
      setState(j)
      if (j.status === 'running') timer = setTimeout(() => load(model), 2000)
    } catch { setState({ status: 'error' }) }
  }
  createEffect(() => load(props.model))
  // Al desactivar el modelo (props.model queda vacío) la prueba en curso se corta de verdad, no solo la interfaz.
  async function cancel(model) {
    stop()
    if (!model) return
    try { await fetch(`/api/agent/reliability?model=${encodeURIComponent(model)}`, { method: 'DELETE' }) } catch { /* sin red: nada que cortar */ }
  }
  createEffect(() => { if (!props.model && props.stopFor) cancel(props.stopFor) })
  onCleanup(() => { if (state().status === 'running') cancel(props.model || props.stopFor) })

  async function probar() {
    setState({ status: 'running' })
    try { await fetch('/api/agent/reliability', { method: 'POST', headers: J, body: JSON.stringify({ model: props.model }) }) } catch { setState({ status: 'error' }); return }
    timer = setTimeout(() => load(props.model), 1500)
  }

  // «Verificar ahora»: perfil rápido del banco en segundo plano (el backend respeta el cerrojo de un solo LLM)
  async function verificar() {
    setState(s => ({ ...s, status: 'running' }))
    try { await fetch('/api/agent/reliability', { method: 'POST', headers: J, body: JSON.stringify({ model: props.model, perfil: 'rapido' }) }) } catch { setState({ status: 'error' }); return }
    timer = setTimeout(() => load(props.model), 2000)
  }

  const p = () => state().profile
  const best = () => (p()?.recommended_mode === 'native' ? p().native : p()?.structured)
  return (
    <Show when={props.model}>
      <div class="rel" role="status" aria-live="polite" style="margin-top:10px;font-size:var(--fs-sm);color:var(--text-2)">
        <ModelClassInfo info={state().model_class} busy={state().status === 'running'} onVerify={verificar} />
        <ToolsLabel label={state().tools_label} />
        <Show when={state().status === 'done' && p()}>
          <span style={`font-weight:700;color:${COLOR[p().tools_rating] || 'var(--text-2)'}`}>● {t('rel.tools')}: {t('rel.' + p().tools_rating)}</span>
          <span style="color:var(--text-3)"> · {t('rel.mode')}: {p().recommended_mode}{best() ? ` (${best().passed}/${best().total})` : ''}</span>
          <Show when={p().tools_rating === 'fiable'}>
            <span class="rel-badge" style="margin-left:8px;padding:1px 8px;border-radius:999px;font-size:var(--fs-xs);background:color-mix(in srgb, var(--green,#4ade80) 18%, transparent)">✓ {t('rel.verified')}</span>
          </Show>
          <span style="color:var(--text-3);font-size:var(--fs-xs)">
            <Show when={p().json_ok != null}> · JSON {p().json_ok ? '✓' : '✗'}</Show>
            <Show when={p().no_call_ok != null}> · {t('rel.no_call')} {p().no_call_ok ? '✓' : '✗'}</Show>
            <Show when={p().vision_ok != null}> · {t('rel.vision')} {p().vision_ok ? '✓' : '✗'}</Show>
            <Show when={p().tested_at}> · {new Date(p().tested_at * 1000).toLocaleDateString()}</Show>
          </span>
        </Show>
        <Show when={state().status === 'none' || state().status === 'error'}>
          <span style="color:var(--text-3)">{state().status === 'error' ? t('rel.error') : t('rel.untested')}</span>
        </Show>
        <Show when={state().status === 'running'}>
          <span class="spin" style="width:12px;height:12px;display:inline-block;vertical-align:-2px" /> {t('rel.running')}
          <button class="btn btn-glass" style="margin-left:10px;padding:2px 10px;font-size:var(--fs-xs)" onClick={async () => { await cancel(props.model); setState({ status: 'none' }) }}>{t('rel.cancel')}</button>
        </Show>
        <Show when={state().status !== 'running'}>
          <button class="btn btn-glass" style="margin-left:10px;padding:2px 10px;font-size:var(--fs-xs)" onClick={probar}>{state().status === 'done' ? t('rel.retest') : t('rel.test')}</button>
        </Show>
        <VisionStatus model={props.model} />
      </div>
    </Show>
  )
}
