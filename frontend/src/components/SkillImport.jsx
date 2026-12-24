import { toast } from './Toaster.jsx'
import { ask } from '../services/dialog.js'
/**
 * SkillImport — importar una skill portable (.zip) con vista previa ANTES de instalar (NEW-40/41/60/62).
 *
 * Enseña: estado de firma e integridad (procedencia, no permisos), quién puede lanzarla, dónde se ejecuta, a qué
 * destinos de red puede salir y qué datos salen. Al actualizar una ya instalada, el diff de lo que AMPLÍA exige
 * confirmación expresa. También gestiona las claves de publicantes de confianza (añadir y revocar).
 */
import { createSignal, createResource, For, Show } from 'solid-js'
import axios from 'axios'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'

const BOX = 'background:var(--bg-2);border-radius:var(--rad-base);padding:var(--sp-2) var(--sp-3);display:flex;flex-direction:column;gap:var(--sp-1);font-size:var(--fs-xs);color:var(--text-2)'
const INPUT = 'background:var(--inset-surface);border:1px solid var(--glass-border);border-radius:var(--rad-base);padding:var(--sp-1) var(--sp-2);font-size:var(--fs-xs);color:var(--text-1)'

function toBase64(file) {
  return new Promise((ok, ko) => {
    const r = new FileReader()
    r.onload = () => ok(String(r.result).split(',')[1] || '')
    r.onerror = ko
    r.readAsDataURL(file)
  })
}

export function netText(list) {
  if (list === null || list === undefined) return t('skl.net_global')
  if (!list.length) return t('skl.net_none')
  return list.map(d => `${d.host} (${(d.methods || []).join(', ')})`).join(' · ')
}

export default function SkillImport(props) {
  const [zip, setZip] = createSignal('')
  const [preview, setPreview] = createSignal(null)
  const [review, setReview] = createSignal(null)
  const [msg, setMsg] = createSignal('')
  const [keys, { refetch }] = createResource(async () => (await axios.get('/api/skills/trust/keys')).data.keys || [])
  const [kform, setKform] = createSignal({ key_id: '', publisher: '', public_key: '' })

  async function choose(e) {
    const f = e.target.files && e.target.files[0]
    if (!f) return
    setMsg(''); setReview(null)
    try {
      const b = await toBase64(f)
      setZip(b)
      const r = await axios.post('/api/skills/import', { zip_base64: b, inspect_only: true })
      setPreview(r.data.preview)
    } catch (err) { setPreview(null); setMsg(errorMessage(err) || 'Error') }
  }

  async function install(accept) {
    const p = preview()
    if (!p) return
    try {
      const r = await axios.post('/api/skills/import', { zip_base64: zip(), source: 'archivo .zip',
                                                         replace: !!p.update_review, accept_review: !!accept })
      setMsg(''); toast.success(r.data.updated ? t('skl.updated') : t('skl.installed'))
      setPreview(null); setReview(null); setZip('')
      props.onDone && props.onDone()
    } catch (err) {
      if (err.response && err.response.status === 409 && err.response.data.status === 'pending_review') {
        setReview(err.response.data.review)
      } else setMsg(errorMessage(err) || 'Error')
    }
  }

  async function addKey() {
    try {
      await axios.post('/api/skills/trust/keys', kform())
      setKform({ key_id: '', publisher: '', public_key: '' }); refetch()
    } catch (err) { setMsg(errorMessage(err) || 'Error') }
  }
  async function revoke(id) {
    if (!await ask(t('skl.revoke_confirm'))) return
    await axios.post(`/api/skills/trust/keys/${encodeURIComponent(id)}/revoke`, { reason: '' })
    refetch()
  }

  return (
    <div style="display:flex;flex-direction:column;gap:var(--sp-2);margin-top:var(--sp-3)">
      <label class="btn btn-ghost" style="font-size:var(--fs-xs);align-self:flex-start;cursor:pointer">
        {t('skl.import')}
        <input type="file" accept=".zip,application/zip" onChange={choose} />
      </label>
      <Show when={preview()}>{p => (
        <div style={BOX}>
          <strong style="color:var(--text-1)">{p().name}</strong>
          <span>{t('skl.integrity')}: {t('skl.st_' + ((p().integrity || {}).status || 'unsigned'))}
            <Show when={(p().integrity || {}).publisher}> — {p().integrity.publisher}</Show></span>
          <span style="color:var(--text-3)">{t('skl.sig_note')}</span>
          <Show when={p().policy}>
            <span>{t('skl.invocation')}: {t('skl.inv_' + p().policy.invocation)} · {t('skl.execution')}: {t('skl.exec_' + p().policy.execution)}</span>
            <span>{t('skl.network')}: {netText(p().policy.network_effective)}</span>
            <Show when={p().policy.network_data}><span>{t('skl.net_data')}: {p().policy.network_data}</span></Show>
          </Show>
          <span>{t('skl.class')}: {p().classification.class}</span>
          <Show when={p().update_review && Object.keys(p().update_review).length}>
            <span style="color:var(--red)">{t('skl.review_needed')}: {JSON.stringify(p().update_review)}</span>
          </Show>
          <div style="display:flex;gap:var(--sp-2)">
            <Show when={!review()} fallback={
              <button class="btn btn-glass" style="font-size:var(--fs-xs)" onClick={() => install(true)}>{t('skl.accept_review')}</button>}>
              <button class="btn btn-glass" style="font-size:var(--fs-xs)" onClick={() => install(false)}>
                {p().update_review ? t('skl.update') : t('skl.install')}
              </button>
            </Show>
            <button class="btn btn-ghost" style="font-size:var(--fs-xs)" onClick={() => { setPreview(null); setReview(null) }}>{t('chat.close')}</button>
          </div>
        </div>
      )}</Show>
      <Show when={msg()}><div style="font-size:var(--fs-xs);color:var(--text-3)">{msg()}</div></Show>

      <details>
        <summary style="font-size:var(--fs-xs);color:var(--text-3);cursor:pointer">{t('skl.keys_title')}</summary><div class="disclosure-grid"><div>
        <div style={BOX}>
          <span style="color:var(--text-3)">{t('skl.keys_desc')}</span>
          <For each={keys() || []}>{k => (
            <div style="display:flex;justify-content:space-between;align-items:center;gap:var(--sp-2)">
              <span>{k.publisher || k.key_id} · {k.key_id} · {t('skl.key_' + k.status)}</span>
              <Show when={k.status !== 'revoked'}>
                <button class="btn btn-ghost" style="font-size:var(--fs-xs)" onClick={() => revoke(k.key_id)}>{t('skl.revoke')}</button>
              </Show>
            </div>
          )}</For>
          <input aria-label={t('skl.key_id')} placeholder={t('skl.key_id')} value={kform().key_id} style={INPUT}
                 onInput={e => setKform({ ...kform(), key_id: e.target.value })} />
          <input aria-label={t('skl.publisher')} placeholder={t('skl.publisher')} value={kform().publisher} style={INPUT}
                 onInput={e => setKform({ ...kform(), publisher: e.target.value })} />
          <input aria-label={t('skl.public_key')} placeholder={t('skl.public_key')} value={kform().public_key} style={INPUT}
                 onInput={e => setKform({ ...kform(), public_key: e.target.value })} />
          <button class="btn btn-glass" style="font-size:var(--fs-xs);align-self:flex-start" onClick={addKey}>{t('skl.add_key')}</button>
        </div>
      </div></div></details>
    </div>
  )
}
