/**
 * ADV-DIAG · Interruptor de «Diagnóstico avanzado» en Configuración → General (temporal, se quita antes de publicar la 1.2).
 * Apagado por defecto. Usa los mismos controles que el resto de Configuración (SettingRow + Toggle).
 */
import { createSignal, onMount, Show } from 'solid-js'
import axios from 'axios'
import { ta } from './i18n.js'
import { Toggle, SettingRow } from '../SettingControls.jsx'

export const [advEnabled, setAdvEnabled] = createSignal(false)

export async function loadAdvState() {
  try { setAdvEnabled(!!(await axios.get('/api/advdiag/state')).data.enabled) } catch { setAdvEnabled(false) }
}

/** Cambia el estado en el backend. Devuelve el texto del error, o '' si fue bien. */
export async function changeAdvState(v) {
  setAdvEnabled(v)
  try { setAdvEnabled(!!(await axios.put('/api/advdiag/state', { enabled: v })).data.enabled); return '' }
  catch (e) { setAdvEnabled(!v); return e?.response?.data?.error || e.message }
}

export default function AdvancedDiagnosticsToggle() {
  const [err, setErr] = createSignal('')
  onMount(loadAdvState)
  async function change(v) {
    setErr('')
    setErr(await changeAdvState(v))
  }
  return (
    <div id="cfg-advdiag" class="cfg-subsection">
      <div class="cfg-subhead">{ta('setting')}</div>
      <div class="panel-page u-embed">
        <SettingRow title={ta('row')} desc={ta('setting_desc')}>
          <Toggle checked={advEnabled()} onChange={change} />
        </SettingRow>
        <Show when={err()}><div class="adv-toggle-err">{err()}</div></Show>
      </div>
    </div>
  )
}
