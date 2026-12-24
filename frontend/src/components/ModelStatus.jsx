/**
 * ModelStatus.jsx — MOD-04: el ÚNICO componente que dice cómo está el modelo (ausente · cargando · listo · degradado · error),
 * por qué y qué hacer. Si el modelo cambió solo, explica el cambio. Usado por SysIndicator e InferenceHealth.
 */
import { createSignal, onMount, onCleanup, Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { describe, fetchModelState } from '../services/modelState.js'

const fill = (s, p) => Object.entries(p || {}).reduce((acc, [k, v]) => acc.replace(`{${k}}`, v), s)

export default function ModelStatus(props) {
  const [st, setSt] = createSignal(null)
  const d = () => describe(st())
  async function load() { setSt(await fetchModelState(props.model || '', { loading: !!props.loading })) }
  onMount(() => { load(); if (props.poll !== false) { const id = setInterval(() => !document.hidden && load(), props.every || 8000); onCleanup(() => clearInterval(id)) } })
  return (
    <div class="model-status" data-testid="model-status" data-state={d().state} role="status" aria-live="polite">
      <div class="ms-head">
        <span class={`sm-dot sm-dot-${d().dot}`} aria-hidden="true" />
        <b>{t(d().stateKey)}</b>
        <Show when={d().model}><span class="ms-model">{d().model}</span></Show>
      </div>
      <div class="ms-cause" data-testid="model-status-cause">{fill(t(d().causeKey), d().params)}</div>
      <Show when={d().actionKey}><div class="ms-action" data-testid="model-status-action">{t(d().actionKey)}</div></Show>
      <Show when={d().switch}>
        <div class="ms-switch" data-testid="model-status-switch">{fill(t('modelstate.switched'), { from: d().switch.from || '—', to: d().switch.to })} {t(d().switchKey)}</div>
      </Show>
    </div>
  )
}
