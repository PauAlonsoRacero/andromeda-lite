/**
 * DeviceSettings.jsx — 13-dic: Configuración → General → Equipo.
 * Reúne lo que antes estaba disperso: el tipo de equipo (antes «¿No es correcto? Cambiar» en el popover del icono)
 * y el perfil de huella mínima (antes en Modelos de IA).
 */
import { createSignal, For, Show, onMount } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { chassisOverride, setChassisOverride } from '../stores/settings.js'
import { errorMessage } from '../services/errors.js'
import { SettingRow, Toggle } from './SettingControls.jsx'
import { KINDS } from './SysIndicator.jsx'

export default function DeviceSettings() {
  const [detected, setDetected] = createSignal('generic')
  const [fp, setFp] = createSignal(null)
  const [msg, setMsg] = createSignal('')
  onMount(async () => {
    try { setDetected((await axios.get('/api/system/info')).data?.machine?.kind || 'generic') } catch { /* sin dato: genérico */ }
    try { setFp((await axios.get('/api/power/footprint')).data) } catch (e) { setMsg(errorMessage(e)) }
  })
  async function setProfile(minimal) {
    try { setFp((await axios.put('/api/power/footprint', { profile: minimal ? 'minimal' : 'full' })).data); setMsg(t('fp.restart')) } catch (e) { setMsg(errorMessage(e)) }
  }
  const cmp = (k) => { const c = fp()?.comparison?.[k]; return c && c.source === 'measured' ? `${c.full} → ${c.minimal}` : t('tasks.unknown') }

  return (
    <div class="panel-page u-embed">
      <SettingRow title={t('sm.change')} desc={`${t('llm.detected')}: ${t('sm.kind_' + detected())}`}>
        <select class="mac-select" aria-label={t('sm.change')} value={KINDS.includes(chassisOverride()) ? chassisOverride() : ''} onChange={(e) => setChassisOverride(e.currentTarget.value)}>
          <option value="">{t('sm.auto')}</option>
          <For each={KINDS}>{(k) => <option value={k}>{t('sm.kind_' + k)}</option>}</For>
        </select>
      </SettingRow>
      <Show when={fp()}>
        <SettingRow title={t('fp.title')} desc={t('fp.sub')}>
          <Toggle checked={fp().profile === 'minimal'} onChange={setProfile} />
        </SettingRow>
        <details class="llm-more" style="margin-top:-4px">
          <summary>{t('fp.loses')}</summary><div class="disclosure-grid"><div>
          <For each={fp().loses}>{(l) => <div class="llm-detail">{l.text}</div>}</For>
          <div class="llm-detail">{t('fp.keeps')}: {(fp().security_untouched || []).join(', ')}</div>
          <div class="llm-detail">{t('fp.startup')}: {cmp('startup_ms')} · {t('fp.memory')}: {cmp('rss_mb')}</div>
        </div></div></details>
      </Show>
      <Show when={msg()}><div class="llm-note fade-in" role="status">{msg()}</div></Show>
    </div>
  )
}
