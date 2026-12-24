/**
 * ADV-DIAG · Selector «Básico | Avanzado» de la pantalla Diagnóstico (temporal, se quita antes de publicar la 1.2).
 * El selector está siempre a la vista. Con el avanzado apagado, su pestaña explica qué hace y deja activarlo ahí mismo.
 */
import { createSignal, onMount, Show } from 'solid-js'
import { ta } from './i18n.js'
import { advEnabled, changeAdvState, loadAdvState } from './AdvancedDiagnosticsToggle.jsx'
import AdvancedDiagnostics from './AdvancedDiagnostics.jsx'
import { advMode as mode, setAdvMode as setMode } from './nav.js'

function AdvOff() {
  const [err, setErr] = createSignal('')
  const [busy, setBusy] = createSignal(false)
  async function turnOn() {
    setBusy(true); setErr('')
    setErr(await changeAdvState(true))
    setBusy(false)
  }
  return (
    <section class="adv-off">
      <h2>{ta('off_title')}</h2>
      <p>{ta('off_desc')}</p>
      <button class="btn btn-primary" data-testid="adv-turn-on" disabled={busy()} onClick={turnOn}>{ta('turn_on')}</button>
      <Show when={err()}><p class="adv-toggle-err" role="alert">{err()}</p></Show>
    </section>
  )
}

export default function DiagnosticsTabs(props) {
  onMount(loadAdvState)
  const tab = id => (
    <button class="seg-b" classList={{ on: mode() === id }} role="tab" tabindex={mode() === id ? 0 : -1} aria-selected={mode() === id} onClick={() => setMode(id)}>{ta(id)}</button>
  )
  return (
    <>
      <div class="adv-top">
        <div class="seg" role="tablist" aria-label={ta('title')}>{tab('basic')}{tab('advanced')}</div>
      </div>
      <Show when={mode() === 'advanced'} fallback={props.children}>
        <Show when={advEnabled()} fallback={<AdvOff />}><AdvancedDiagnostics /></Show>
      </Show>
    </>
  )
}
