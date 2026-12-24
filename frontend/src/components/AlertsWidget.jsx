/**
 * AlertsWidget.jsx — Configuración de alertas y notificaciones estilo Claude.
 * Notificaciones: respuesta terminada, VRAM baja, Ollama desconectado, errores.
 * Las preferencias viven en stores/settings.js; quien vigila y avisa es services/alertWatch.js.
 */
import { playSound } from '../services/sound.js'
import { Toggle, SettingRow } from './SettingControls.jsx'
import { createSignal, onMount, onCleanup, For, Show } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { alertPrefs, setAlertPrefs } from '../stores/settings.js'
import Icon from './Icon'

export function notifyComplete(latencyMs) {
  if (alertPrefs().onComplete && alertPrefs().browserNotif) {
    _showBrowserNotif('Respuesta completada', `Andromeda terminó en ${(latencyMs/1000).toFixed(1)}s`)
  }
  if (alertPrefs().onComplete && alertPrefs().sound) _playSound()
}
/** Un widget de MLOps entró en «mal»: aviso del sistema si el usuario lo activó (misma preferencia que el resto de alertas). */
export function notifyMetric(title, value) {
  if (alertPrefs().browserNotif) _showBrowserNotif(title, value)
}
function _showBrowserNotif(title, body) {
  if (typeof Notification === 'undefined') return
  if (Notification.permission === 'granted') new Notification(title, { body })
}
function _playSound() { playSound('task_done') }      // SND-03: sin osciladores propios: el motor común y sus reglas

export default function AlertsWidget() {
  const [alerts, setAlerts] = createSignal([])
  let interval

  function update(key, val) {
    setAlertPrefs({ ...alertPrefs(), [key]: val })
    // Pedir permiso de notificaciones del navegador si se activa
    if (key === 'browserNotif' && val && typeof Notification !== 'undefined') {
      Notification.requestPermission()
    }
  }

  async function checkAlerts() {
    try {
      const r = await axios.get('/api/alerts')
      setAlerts(r.data.alerts || [])
    } catch { /* carga de fondo: un fallo puntual no debe molestar al usuario */ }
  }

  onMount(() => {
    checkAlerts()
    interval = setInterval(checkAlerts, 30_000)
  })
  onCleanup(() => clearInterval(interval))

  return (
    <div class="panel-page" style="max-width:760px">
      <div style="font-size:var(--fs-lg);font-weight:700;margin-bottom:6px">{t('ui2.alerts_notif')}</div>
      <div style="font-size:var(--fs-base);color:var(--text-3);margin-bottom:24px">{t('alert.subtitle')}</div>

      {/* Alertas activas ahora mismo */}
      <Show when={alerts().length > 0}>
        <div style="margin-bottom:24px">
          <div class="set-cap" style="margin-bottom:10px">{t('ui2.active_now')}</div>
          <For each={alerts()}>
            {(a) => (
              <div class="banner banner-warn" style="margin-bottom:8px">
                <Icon name="dot" size={10} style={`color:${a.level === 'critical' ? 'var(--red)' : a.level === 'warning' ? 'var(--amber, #e0a030)' : 'var(--blue, #5b78f5)'}`} />
                <div style="font-size:var(--fs-base)">{a.message}</div>
              </div>
            )}
          </For>
        </div>
      </Show>

      <div class="set-cap" style="margin:8px 0 4px">{t('alert.events')}</div>
      <SettingRow title={t('alert.resp_done')} desc={t('alert.resp_done_d')}>
        <Toggle checked={alertPrefs().onComplete} onChange={v => update('onComplete', v)} />
      </SettingRow>
      <SettingRow title={t('alert.low_vram')} desc={t('alert.low_vram_d')}>
        <Toggle checked={alertPrefs().onVramLow} onChange={v => update('onVramLow', v)} />
      </SettingRow>
      <SettingRow title={t('alert.ollama_disc')} desc={t('alert.ollama_disc_d')}>
        <Toggle checked={alertPrefs().onOllamaDown} onChange={v => update('onOllamaDown', v)} />
      </SettingRow>
      <SettingRow title={t('alert.errors')} desc={t('alert.errors_d')}>
        <Toggle checked={alertPrefs().onError} onChange={v => update('onError', v)} />
      </SettingRow>

      <div class="set-cap" style="margin:24px 0 4px">{t('alert.how')}</div>
      <SettingRow title={t('alert.sys_notif')} desc={t('alert.sys_notif_d')}>
        <Toggle checked={alertPrefs().browserNotif} onChange={v => update('browserNotif', v)} />
      </SettingRow>
      <SettingRow title={t('alert.sound')} desc={t('alert.sound_d')}>
        <Toggle checked={alertPrefs().sound} onChange={v => update('sound', v)} />
      </SettingRow>
    </div>
  )
}

