/**
 * FootprintCard.jsx — NEW-49: perfil de huella mínima (Modelos). Enseña qué se pierde ANTES de activarlo, qué no cambia (seguridad) y
 * solo compara mediciones reales de arranque y memoria; sin las dos mediciones dice «desconocido».
 */
import { createSignal, For, Show, onMount } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'

export default function FootprintCard() {
  const [st, setSt] = createSignal(null)
  const [msg, setMsg] = createSignal('')
  async function load() { try { setSt((await axios.get('/api/power/footprint')).data) } catch (e) { setMsg(errorMessage(e)) } }
  onMount(load)
  async function set(profile) {
    try { setSt((await axios.put('/api/power/footprint', { profile })).data); setMsg(t('fp.restart')) } catch (e) { setMsg(errorMessage(e)) }
  }
  const cmp = (k) => { const c = st()?.comparison?.[k]; return c && c.source === 'measured' ? `${c.full} → ${c.minimal}` : t('tasks.unknown') }
  return (
    <section class="sheet-card" data-testid="footprint-card">
      <h4 class="section-title">{t('fp.title')}</h4>
      <Show when={st()}>
        <p class="section-sub">{t('fp.sub')}</p>
        <details><summary>{t('fp.loses')}</summary><div class="disclosure-grid"><div><For each={st().loses}>{(l) => <div class="code-gitfile">{l.text}</div>}</For></div></div></details>
        <div class="sheet-note">{t('fp.keeps')}: {st().security_untouched.join(', ')}</div>
        <div class="code-gitfile">{t('fp.startup')}: {cmp('startup_ms')} · {t('fp.memory')}: {cmp('rss_mb')}</div>
        <button class="btn btn-glass" aria-pressed={st().profile === 'minimal'} onClick={() => set(st().profile === 'minimal' ? 'full' : 'minimal')}>
          {st().profile === 'minimal' ? t('fp.to_full') : t('fp.to_min')}
        </button>
      </Show>
      <Show when={msg()}><div class="sheet-note" role="status">{msg()}</div></Show>
    </section>
  )
}
