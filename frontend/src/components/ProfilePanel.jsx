import { t as t17 } from './../stores/i18n.js'
import { toast } from './Toaster.jsx'
import { ask } from '../services/dialog.js'
/**
 * ProfilePanel.jsx — Perfil de la cuenta. Permite completar/editar datos
 * (nombre visible, email, ubicación, organización) y cambiar la contraseña.
 * Los datos se guardan en el backend vía /api/auth/profile.
 */
import { createSignal, onMount, Show } from 'solid-js'
import axios from 'axios'
import { session, logout } from '../stores/auth'
import { editionLabel } from '../stores/edition'
import { t } from '../stores/i18n.js'
import { errorMessage } from '../services/errors.js'
import { saveTextFile } from '../services/download.js'

export default function ProfilePanel(props) {
  const [name, setName]       = createSignal('')
  const [email, setEmail]     = createSignal('')
  const [location, setLocation] = createSignal('')
  const [org, setOrg]         = createSignal('')
  const [loading, setLoading] = createSignal(true)
  const [saving, setSaving]   = createSignal(false)
  const [msg, setMsg]         = createSignal(null)

  // Cambio de contraseña
  const [curPw, setCurPw]     = createSignal('')
  const [newPw, setNewPw]     = createSignal('')
  const [pwMsg, setPwMsg]     = createSignal(null)
  const [pwBusy, setPwBusy]   = createSignal(false)

  // RGPD
  const [gdprBusy, setGdprBusy] = createSignal(false)
  const [gdprMsg, setGdprMsg]   = createSignal(null)

  async function exportData() {
    setGdprBusy(true); setGdprMsg(null)
    try {
      const r = await axios.get('/api/cloud/export', { params: { confirm: 'EXPORT' } })   // SEC-08: segundo paso
      const blob = new Blob([JSON.stringify(r.data, null, 2)], { type: 'application/json' })
      await saveTextFile('andromeda-mis-datos.json', await blob.text(), 'application/json')
      setGdprMsg('✓ ' + t('prof.data_downloaded'))
    } catch (e) {
      setGdprMsg(t('prof.data_download_error'))
    }
    setGdprBusy(false)
  }

  async function deleteAccount() {
    if (!await ask(t('ui2.delete_account') + '?')) return
    if (!await ask(t('ui2.delete_account') + ' (2/2)?')) return
    setGdprBusy(true); setGdprMsg(null)
    try {
      await axios.delete('/api/cloud/account', { data: { confirm: 'DELETE' } })   // SEC-08: segundo paso explícito
      logout()
    } catch (e) {
      setGdprMsg(t('ui2.delete_account') + ': ' + t('err.generic'))
      setGdprBusy(false)
    }
  }

  onMount(async () => {
    try {
      const r = await axios.get('/api/auth/profile')
      const p = r.data.profile || {}
      setName(p.display_name || session()?.username || '')
      setEmail(p.email || '')
      setLocation(p.location || '')
      setOrg(p.organization || '')
    } catch {
      setName(session()?.username || '')
    }
    setLoading(false)
  })

  async function save() {
    setSaving(true); setMsg(null)
    try {
      await axios.put('/api/auth/profile', {
        display_name: name(), email: email(), location: location(), organization: org(),
      })
      toast.success(t17('sess.saved'))
    } catch (e) {
      setMsg(errorMessage(e))
    }
    setSaving(false)
  }

  async function changePassword() {
    if (newPw().length < 8) { setPwMsg(t('pp.password_min')); return }
    setPwBusy(true); setPwMsg(null)
    try {
      await axios.post('/api/auth/change-password', { current_password: curPw(), new_password: newPw() })
      setPwMsg('✓ Contraseña actualizada')
      setCurPw(''); setNewPw('')
      setTimeout(() => setPwMsg(null), 3000)
    } catch (e) {
      setPwMsg(errorMessage(e, 'err.password_change_failed'))
    }
    setPwBusy(false)
  }

  const plan = () => (session()?.plan || 'free').toUpperCase()

  return (
    <div class="panel-page" style="max-width:760px">
      <div style="display:flex;align-items:center;gap:16px;margin-bottom:8px">
        <div style="width:56px;height:56px;border-radius:50%;background:var(--grad-primary);display:flex;align-items:center;justify-content:center;font-weight:700;font-size:var(--fs-lg);color:#fff;flex-shrink:0">
          {(name() || session()?.username || '?')[0].toUpperCase()}
        </div>
        <div>
          <div style="font-size:var(--fs-lg);font-weight:700">{name() || session()?.username}</div>
          <div style="font-size:var(--fs-sm);color:var(--text-3)">
            Plan <span style={`font-weight:700;${plan()==='PRO'?'color:var(--purple)':'color:var(--text-2)'}`}>{plan()}</span> · {editionLabel()}
          </div>
        </div>
      </div>

      <Show when={!loading()}>
        {/* Datos de la cuenta */}
        <div class="set-cap" style="margin:24px 0 12px">{t('ui2.account_data')}</div>
        <div style="display:flex;flex-direction:column;gap:14px">
          <Field label={t('prof.display_name')} value={name()} onInput={setName} placeholder={t('prof.ph_yourname')} />
          <Field label="Email" value={email()} onInput={setEmail} placeholder={t('prof.ph_email')} type="email" />
          <Field label={t('prof.location')} value={location()} onInput={setLocation} placeholder={t('prof.ph_city')} />
          <Field label={t('prof.organization')} value={org()} onInput={setOrg} placeholder={t('prof.ph_company')} />
        </div>
        <div style="display:flex;align-items:center;gap:14px;margin-top:16px">
          <button class="btn btn-primary" onClick={save} disabled={saving()}>
            {saving() ? '…' : 'Guardar cambios'}
          </button>
          <Show when={msg()}><span style="font-size:var(--fs-base);color:var(--text-2)">{msg()}</span></Show>
        </div>

        {/* Cambiar contraseña */}
        <div class="set-cap" style="margin:32px 0 12px">{t('prof.security')}</div>
        <div style="display:flex;flex-direction:column;gap:14px;max-width:420px">
          <Field label={t('prof.cur_pw')} value={curPw()} onInput={setCurPw} type="password" placeholder="••••••••" />
          <Field label={t('prof.new_pw')} value={newPw()} onInput={setNewPw} type="password" placeholder={t('prof.ph_min8')} />
        </div>
        <div style="display:flex;align-items:center;gap:14px;margin-top:16px">
          <button class="btn btn-glass" onClick={changePassword} disabled={pwBusy()}>
            {pwBusy() ? '…' : t('pp.change_password')}
          </button>
          <Show when={pwMsg()}><span style="font-size:var(--fs-base);color:var(--text-2)">{pwMsg()}</span></Show>
        </div>

        {/* Plan */}
        <Show when={plan() !== 'PRO'}>
          <div style="margin-top:32px;padding:16px;border-radius:14px;background:var(--inset-surface);border:1px solid var(--glass-border)">
            <div style="font-size:var(--fs-base);font-weight:700;margin-bottom:4px">{t('prof.want_more')}</div>
            <div style="font-size:var(--fs-sm);color:var(--text-3);line-height:1.6">
              {t17('profile.pro_adds_multi_ai_ui')}
            </div>
          </div>
        </Show>

        <div style="margin-top:28px">
          <button class="btn btn-ghost" style="font-size:var(--fs-base);color:var(--red)" onClick={logout}>{t('prof.logout')}</button>
        </div>

        {/* Privacidad / RGPD */}
        <div class="set-cap" style="margin:32px 0 12px">{t('ui2.privacy_data')}</div>
        <div style="font-size:var(--fs-sm);color:var(--text-3);line-height:1.6;margin-bottom:14px">
          {t17('profile.download_your_data_or_ui')}
        </div>
        <div style="display:flex;gap:12px;flex-wrap:wrap">
          <button class="btn btn-glass" onClick={exportData} disabled={gdprBusy()}>{t('ui2.download_data')}</button>
          <button class="btn btn-ghost" style="color:var(--red)" onClick={deleteAccount} disabled={gdprBusy()}>{t('ui2.delete_account')}</button>
        </div>
        <Show when={gdprMsg()}><div style="font-size:var(--fs-base);color:var(--text-2);margin-top:10px">{gdprMsg()}</div></Show>
      </Show>
    </div>
  )
}

function Field(props) {
  return (
    <label style="display:flex;flex-direction:column;gap:6px">
      <span style="font-size:var(--fs-sm);color:var(--text-2);font-weight:600">{props.label}</span>
      <input aria-label={props.placeholder}
        class="g-input"
        type={props.type || 'text'}
        value={props.value}
        placeholder={props.placeholder}
        onInput={e => props.onInput(e.target.value)}
        style="padding:10px 12px;border-radius:10px;background:var(--field-bg);border:1px solid var(--glass-border);color:var(--text-1);font-family:var(--font);font-size:var(--fs-base)"
      />
    </label>
  )
}
