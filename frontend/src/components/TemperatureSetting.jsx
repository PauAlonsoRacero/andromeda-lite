/** Temperatura de las respuestas. Sin elegir (null) manda la que recomienda el fabricante de cada modelo; el botón vuelve a ella. */
import { Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { temperature, setTemperature } from '../stores/settings.js'
import { SettingRow } from './SettingControls.jsx'

export default function TemperatureSetting() {
  return (
    <SettingRow title={`${t('gen.temperature')}: ${temperature()?.toFixed(1) ?? t('gen.temp_auto')}`} desc={t('gen.temp_desc')}>
      <input type="range" aria-label={t('gen.temperature')} min="0" max="1.5" step="0.1" value={temperature() ?? 1}
        onInput={e => setTemperature(parseFloat(e.target.value))}
        class="settingspanel-input-width-44" />
      <Show when={temperature() != null}>
        <button class="btn btn-glass btn-xs" onClick={() => setTemperature(null)}>{t('gen.temp_auto')}</button>
      </Show>
    </SettingRow>
  )
}
