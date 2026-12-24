/** DelegatedSites.jsx — NEW-38: sitios del navegador delegado (perfil dedicado por sitio, nunca el personal).
 * Autorizar leer/actuar, abrir/cerrar la sesión delegada y «cerrar sesión» (borra el perfil y sus cookies). */
import { For, Show, createSignal, onMount } from 'solid-js'
import { t } from '../stores/i18n.js'

const H = { 'Content-Type': 'application/json' }
const call = (a, b) => fetch('/api/browser/delegated' + (a ? '/' + a : ''), { method: a ? 'POST' : 'GET', headers: H, body: b ? JSON.stringify(b) : undefined }).then(r => r.json()).catch(() => null)

export default function DelegatedSites() {
  const [s, setS] = createSignal({ sites: [], session: null })
  const [site, setSite] = createSignal('')
  const [mode, setMode] = createSignal('read')
  const [err, setErr] = createSignal('')
  const go = async (a, b) => { const r = await call(a, b); if (!r) return; if (r.error_key) setErr(r.error_key); else { setErr(''); setS(r) } }
  onMount(() => go(''))
  return (
    <details class="ho-bar">
      <summary>{t('dlg.title')}<Show when={s().session}> · {s().session.site}</Show></summary><div class="disclosure-grid"><div>
      <form onSubmit={(e) => { e.preventDefault(); go('grant', { site: site(), mode: mode() }) }}>
        <input type="text" value={site()} onInput={(e) => setSite(e.currentTarget.value)} placeholder="example.com" aria-label={t('dlg.title')} spellcheck={false} />
        <select value={mode()} onChange={(e) => setMode(e.currentTarget.value)} aria-label={t('dlg.mode')}>
          <option value="read">{t('dlg.read')}</option><option value="act">{t('dlg.act')}</option>
        </select>
        <button class="btn btn-glass" type="submit">{t('dlg.add')}</button>
      </form>
      <For each={s().sites}>{(x) => <div>
        <span>{x.site} · {t('dlg.' + x.mode)}{x.expired ? ' · ' + t('err.dlg_expired') : ''}</span>
        <Show when={s().session?.site === x.site} fallback={<button class="btn btn-glass" onClick={() => go('start', { site: x.site })}>{t('dlg.start')}</button>}>
          <button class="btn btn-glass" onClick={() => go('end')}>{t('dlg.end')}</button>
        </Show>
        <button class="btn btn-glass" onClick={() => go('revoke', { site: x.site })}>{t('dlg.logout')}</button>
      </div>}</For>
      <Show when={err()}><span class="term-err" role="alert"> {t(err())}</span></Show>
    </div></div></details>
  )
}
