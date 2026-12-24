/**
 * SoundSettings.jsx — SND-05: Ajustes de sonido. Nivel (Apagado · Esenciales · Completo), «también en segundo plano»,
 * volumen y una muestra por categoría. Cambiar un ajuste solo reproduce una MUESTRA (no un evento real).
 */
import { For, Show } from 'solid-js'
import { Toggle, SettingRow } from './SettingControls.jsx'
import { soundOn, setSoundOn, soundVolume, setSoundVolume, soundLevel, setSoundLevel, soundBackground, setSoundBackground } from '../stores/settings.js'
import { previewSound, LEVELS } from '../services/sound.js'
import { t } from '../stores/i18n.js'

// Una muestra por categoría del manifiesto
export const SAMPLES = [['marca', 'ready'], ['atencion', 'approval_needed'], ['resultado', 'task_done'], ['funcion', 'record_start'],
  ['confirmacion', 'new_item'], ['micro', 'send'], ['contexto', 'incognito_on']]

export default function SoundSettings() {
  const nivel = () => (soundOn() ? soundLevel() : 'off')
  const elegir = (v) => {
    setSoundOn(v !== 'off')
    if (v !== 'off') setSoundLevel(v)
    if (v !== 'off') setTimeout(() => previewSound('success'), 30)
  }
  return (
    <div>
      <div class="cfg-title">{t('snd.title')}</div>
      <SettingRow title={t('snd.level')} desc={t('snd.level_' + nivel() + '_d')}>
        <div class="seg" role="group" aria-label={t('snd.level')}>
          <For each={LEVELS}>{(v) => (
            <button class="seg-b" classList={{ on: nivel() === v }} aria-pressed={nivel() === v} onClick={() => elegir(v)}>{t('snd.level_' + v)}</button>
          )}</For>
        </div>
      </SettingRow>
      <SettingRow title={t('snd.background')} desc={t('snd.background_d')}>
        <Toggle checked={soundBackground()} onChange={setSoundBackground} />
      </SettingRow>
      <SettingRow title={t('snd.volume')} desc={Math.round(soundVolume() * 100) + '%'}>
        <input type="range" class="snd-vol" min="0" max="100" step="1" value={Math.round(soundVolume() * 100)} disabled={nivel() === 'off'}
          aria-label={t('snd.volume')}
          onInput={e => setSoundVolume(Number(e.currentTarget.value) / 100)}
          onChange={() => previewSound('send')} />
      </SettingRow>
      <Show when={nivel() !== 'off'}>
        <div class="set-cap snd-cap">{t('snd.try')}</div>
        <div class="snd-grid">
          <For each={SAMPLES}>
            {([cat, id]) => <button class="btn btn-glass" onClick={() => previewSound(id)}>{t('snd.cat_' + cat)}</button>}
          </For>
        </div>
      </Show>
    </div>
  )
}
