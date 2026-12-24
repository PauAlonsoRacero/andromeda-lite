/**
 * UpdateDialog.jsx — Notas de la versión + instaladores con su huella SHA-256.
 * Andromeda nunca se instala sola: aquí solo se informa y se abre la descarga.
 */
import { For, Show } from 'solid-js'
import { Portal } from 'solid-js/web'
import { t } from '../stores/i18n.js'
const te = (k, fb) => { const v = t(k); return v && v !== k ? v : fb }     // si falta la clave, el texto del servidor
import { renderMarkdown } from '../services/markdown.js'
import { fmtBytes } from '../services/format.js'

const abrir = (url) => fetch('/api/system/open-url', { method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ url }) }).catch(() => {})

export default function UpdateDialog(props) {
  const u = () => props.update
  const auth = () => ({ verified: 'up.auth_verified', unsigned: 'up.auth_unsigned', invalid: 'up.auth_invalid', no_key: 'up.auth_nokey' })[u().authenticity] || 'up.auth_unsigned'
  // Texto veraz según el estado de firma de ESTA release (el servidor solo lo marca «signed»/«unsigned» si la firma de SHA256SUMS lo cubre)
  const signKey = () => u().signing === 'signed' ? 'up.sign_signed' : u().signing === 'unsigned' ? `up.sign_unsigned_${u().platform}` : 'up.sign_unknown'
  return (
    <Portal>
      <div class="sheet-overlay" onClick={(e) => { if (e.target === e.currentTarget) props.onClose() }}>
        <div class="sheet" role="dialog" aria-modal="true" aria-labelledby="up-title">
          <h2 id="up-title" class="sheet-title">{t('up.title')} · v{u().latest}</h2>
          <p class="sheet-sub">{t('up.current')} v{u().current}</p>
          <Show when={u().notes}>
            <div class="sheet-card sheet-notes" innerHTML={renderMarkdown(u().notes)} />
          </Show>
          <div class={`sheet-note up-auth up-auth-${u().authenticity || 'unsigned'}`} role={u().authenticity === 'invalid' ? 'alert' : 'status'}>{t(auth())}</div>
          <For each={u().installers || []}>{(i) => (
            <div class="sheet-card">
              <div class="sheet-kv"><span>{i.name}</span><b>{fmtBytes(i.size)}</b></div>
              <div class="sheet-note"><span>SHA-256:</span> <code class="sheet-hash">{i.sha256 || t('up.no_hash')}</code> <small>{i.sha256 ? t(i.hash_trusted ? 'up.hash_trusted' : 'up.hash_untrusted') : ''}</small></div>
              <Show when={i.url}><button class="btn btn-glass" onClick={() => abrir(i.url)}>{t('up.download')}</button></Show>
            </div>
          )}</For>
          <Show when={u().manual_steps && (u().installers || []).length}><div class="sheet-note">{te(signKey(), u().manual_steps)}</div></Show>
          <div class="sheet-note">{t('up.manual')}</div>
          <div class="sheet-actions">
            <Show when={u().notes_url}><button class="btn btn-glass" onClick={() => abrir(u().notes_url)}>{t('up.notes_web')}</button></Show>
            <button class="btn btn-glass" onClick={props.onClose}>{t('bk.close')}</button>
          </div>
        </div>
      </div>
    </Portal>
  )
}
