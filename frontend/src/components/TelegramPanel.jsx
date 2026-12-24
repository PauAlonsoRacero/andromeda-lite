/** TelegramPanel.jsx — NEW-12: canal de Telegram (long polling). Apagado por defecto; emparejamiento con código de un solo uso;
 * permisos propios del canal (sin terminal ni conectores; archivos solo en lectura si se conceden); revocar y eliminar. */
import { For, Show, createSignal, onMount } from 'solid-js'
import { t } from '../stores/i18n.js'

const H = { 'Content-Type': 'application/json' }
const api = (u, m = 'GET', b) => fetch('/api/channels/telegram' + u, { method: m, headers: H, body: b ? JSON.stringify(b) : undefined }).then(r => r.json()).catch(() => ({ error_key: 'err.network' }))

export default function TelegramPanel() {
  const [s, setS] = createSignal({ permissions: {}, paired: [] })
  const [token, setToken] = createSignal('')
  const [code, setCode] = createSignal(null)
  const [err, setErr] = createSignal('')
  const apply = (r) => { setErr(r?.error_key || ''); if (!r?.error_key && r?.permissions) setS(r) }
  onMount(async () => apply(await api('')))
  const put = async (patch) => apply(await api('', 'PUT', patch))
  return (
    <div class="tg-panel">
      <p class="sheet-note">{t('tg.note')}</p>
      <Show when={err()}><div class="term-note term-err" role="alert">{t(err())}</div></Show>
      <form onSubmit={async (e) => { e.preventDefault(); apply(await api('/token', 'PUT', { token: token() })); setToken('') }}>
        <input type="password" autocomplete="off" placeholder={t('tg.token')} aria-label={t('tg.token')} value={token()} onInput={(e) => setToken(e.currentTarget.value)} />
        <button class="btn btn-glass" type="submit">{t('mail.save')}</button>
      </form>
      <label><input type="checkbox" checked={s().enabled} onChange={(e) => put({ enabled: e.currentTarget.checked })} />{t('tg.enabled')}</label>
      <label><input type="checkbox" checked={s().groups} onChange={(e) => put({ groups: e.currentTarget.checked })} />{t('tg.groups')}</label>
      <label><input type="checkbox" checked={s().attachments} onChange={(e) => put({ attachments: e.currentTarget.checked })} />{t('tg.attachments')}</label>
      <label><input type="checkbox" checked={s().permissions?.files} onChange={(e) => put({ permissions: { files: e.currentTarget.checked } })} />{t('tg.files')}</label>
      <button class="btn btn-glass" disabled={!s().configured} onClick={async () => { const r = await api('/pair', 'POST'); setErr(r.error_key || ''); setCode(r.pairing || null) }}>{t('tg.pair')}</button>
      <Show when={code()}><p><code>/pair {code().code}</code> — {t('tg.pair_hint')}</p></Show>
      <ul aria-label={t('tg.paired')}>
        <For each={s().paired}>{(p) => <li>{p.name || p.chat_id} ({p.type}) <button class="btn btn-glass" onClick={async () => apply(await api(`/paired/${p.chat_id}`, 'DELETE'))}>{t('mail.remove')}</button></li>}</For>
      </ul>
      <button class="btn btn-glass" onClick={async () => apply(await api('/revoke', 'POST'))}>{t('mail.revoke')}</button>
      <button class="btn btn-glass" onClick={async () => { await api('', 'DELETE'); apply(await api('')) }}>{t('tg.delete')}</button>
    </div>
  )
}
