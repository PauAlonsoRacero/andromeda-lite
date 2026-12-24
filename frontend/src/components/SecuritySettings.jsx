import SettingsFold from './SettingsFold.jsx'
import { commitSetting } from '../services/settingsCommit.js'
/**
 * Ajustes → Privacidad y seguridad → vista «Seguridad» (P48 + UI-03).
 * Qué puede hacer Andromeda sin preguntar, con el origen de cada valor y candado si lo fija el administrador; las reglas
 * del motor de permisos por modo; dominios aprobados; carpetas de confianza; historial de aprobaciones; aislamiento y red.
 * Todo cambio persistente pide confirmación antes de guardarse. Sin estilos en línea ni selects nativos.
 */
import { createSignal, onMount, Show, For } from 'solid-js'
import { t } from '../stores/i18n.js'
import Dropdown from './Dropdown.jsx'
import { StateError, StateLoading, StateEmpty } from './State.jsx'
import PolicyRules from './PolicyRules.jsx'          // NEW-42/43: reglas en tus palabras y compromisos con terceros

const ORIGEN = { managed: 'sec.origin_managed', usuario: 'sec.origin_user', proyecto: 'sec.origin_project', defecto: 'sec.origin_default' }
const J = { 'Content-Type': 'application/json' }
const get = async (u) => { try { const r = await fetch(u); return r.ok ? await r.json() : null } catch { return null } }
const hora = (ts) => { try { return new Date(ts * 1000).toLocaleString() } catch { return '' } }

export default function SecuritySettings() {
  const [d, setD] = createSignal(null)
  const [err, setErr] = createSignal('')
  const [pend, setPend] = createSignal(null)               // { key, value, label } a la espera de confirmación
  const [reglas, setReglas] = createSignal(null)
  const [trust, setTrust] = createSignal([])
  const [revocar, setRevocar] = createSignal(null)
  const [aprob, setAprob] = createSignal([])
  const [sb, setSb] = createSignal(null)
  const [net, setNet] = createSignal(null)

  const cargar = async () => {
    const [s, r, tr, ap, sbs, ns] = await Promise.all([get('/api/security/settings'), get('/api/security/rules'), get('/api/security/trust'),
      get('/api/security/approvals?limit=30'), get('/api/sandbox/state'), get('/api/network/status')])
    if (s) setD(s); else setErr(t('sec.load_error'))
    setReglas(r); setTrust(tr?.folders || []); setAprob(ap?.items || []); setSb(sbs); setNet(ns)
  }
  onMount(cargar)
  const valor = (k) => k.split('.').reduce((o, p) => (o == null ? o : o[p]), d()?.settings)

  const [saving, setSaving] = createSignal('')
  const [saved, setSaved] = createSignal('')
  const [activation, setActivation] = createSignal('')
  const aplicar = async () => {
    const p = pend()
    if (!p || saving()) return
    setSaving(p.key)
    setSaved('')
    setErr('')
    try {
      const ack = await commitSetting(p, fetch, true)
      if (!ack) throw new Error()
      setActivation(ack.activation)
      await cargar()
      if (err() || valor(p.key) !== p.value) throw new Error()
      setSaved(p.key)
    } catch { setErr(t('sec.load_error')) }
    finally { setPend(null); setSaving('') }
  }
  const quitarConfianza = async () => {
    const f = revocar()
    if (!f || saving()) return
    setSaving('trust')
    setErr('')
    try {
      const r = await fetch('/api/security/trust/revoke', { method: 'POST', headers: J, body: JSON.stringify({ id: f.id, confirm: 'REVOKE' }) })
      if (!r.ok) throw new Error()
      setRevocar(null)
      await cargar()
    } catch { setErr(t('sec.load_error')) }
    finally { setSaving('') }
  }

  const Fila = (p) => {
    const bloqueado = () => !!d()?.locked?.includes(p.k)
    const opciones = () => (d()?.editable?.[p.k] || []).map((o) => ({ id: String(o), label: t(`sec.v_${String(o)}`) }))
    return (
      <div class="sec-row sec-set">
        <div class="sec-set-text">
          <b>{t(p.label)}</b>
          <small>{t(ORIGEN[d()?.origin?.[p.k] || 'defecto'])}<Show when={bloqueado()}> · 🔒 {t('sec.locked')}</Show></small>
          <Show when={saving() === p.k || saved() === p.k}>
            <div class="sec-result" classList={{ saved: saved() === p.k }} role="status">{t(saved() === p.k ? 'canvas.saved' : 'canvas.saving')}
              <Show when={saved() === p.k && activation() === 'next_check'}><small>{t('sec16.activation')}</small></Show>
            </div>
          </Show>
        </div>
        <Show when={!bloqueado()} fallback={<span class="sec-pill">{t(`sec.v_${String(valor(p.k))}`)}</span>}>
          <Dropdown ariaLabel={t(p.label)} value={String(valor(p.k))} options={opciones()}
            onPick={(v) => { if (!saving() && v !== String(valor(p.k))) setPend({ key: p.k, value: p.bool ? v === 'true' : v, label: t(p.label), shown: t(`sec.v_${v}`) }) }} />
        </Show>
      </div>
    )
  }

  return (
    <div class="sec-view">
      <p class="section-sub">{t('sec.desc')}</p>
      <Show when={d()} fallback={<Show when={err()} fallback={<StateLoading />}><StateError cause={err()} action={{ label: t('state.retry'), onClick: cargar }} /></Show>}>
        <div class="sheet-card">
          <Fila k="permissions.mode" label="sec.mode" />
          <Fila k="sandbox.network.mode" label="sec.network" />
          <Fila k="sandbox.fail_if_unavailable" label="sec.strict" bool />
        </div>
        <Show when={pend()}>
          <div class="sheet-card sec-confirm" role="alertdialog" aria-label={t('sec.confirm_title')}>
            <span>{t('sec.confirm_title')}: <b>{pend().label}</b> → <b>{pend().shown}</b></span>
            <div class="sheet-actions">
              <button disabled={!!saving()} class="btn btn-glass" onClick={() => setPend(null)}>{t('ap.d12_dismiss')}</button>
              <button disabled={!!saving()} class="btn btn-primary" onClick={aplicar}>{t('sec.confirm_apply')}</button>
            </div>
          </div>
        </Show>
        <Show when={err() && d()}><p class="sec-err" role="alert">{err()}</p></Show>

        <h4 class="section-title sec-h">{t('sec.isolation_title')}</h4>
        <div class="sheet-card">
          <div class="sec-row sec-set">
            <div class="sec-set-text"><b>{t('sec.isolation')}</b><small>{sb()?.kind ? t('sec.sb_' + sb().kind) : '—'}</small></div>
            <span class={`sec-pill ${sb()?.isolated ? 'on' : 'warn'}`}>{sb()?.isolated ? t('sec.st_on') : t('sec.st_warn')}</span>
          </div>
          <div class="sec-row sec-set">
            <div class="sec-set-text"><b>{t('sec.network_state')}</b><small>{net()?.offline ? t('sec.v_off') : (net()?.egress_enabled ? t('sec.v_on') : t('sec.v_allowlist'))}</small></div>
            <span class={`sec-pill ${net()?.offline ? 'on' : 'info'}`}>{net()?.offline ? t('sec.offline_on') : t('sec.offline_off')}</span>
          </div>
        </div>

        <h4 class="section-title sec-h">{t('sec.domains_title')}</h4>
        <div class="sheet-card">
          <Show when={(valor('sandbox.network.allowed_domains') || []).length || (valor('sandbox.network.denied_domains') || []).length}
            fallback={<StateEmpty inline title={t('sec.domains_none')} />}>
            <div class="sec-chips">
              <For each={valor('sandbox.network.allowed_domains') || []}>{(x) => <span class="sec-pill on">{x}</span>}</For>
              <For each={valor('sandbox.network.denied_domains') || []}>{(x) => <span class="sec-pill off">✕ {x}</span>}</For>
            </div>
          </Show>
          <small class="sec-note">{t('sec.domains_note')}</small>
        </div>

        <SettingsFold title={t('settings.advanced')}>
        <h4 class="section-title sec-h">{t('sec.rules_title')}</h4>
        <Show when={reglas()?.rows?.length} fallback={<StateEmpty inline title={t('state.empty')} />}>
          <div class="sheet-card"><table class="pv-table">
            <thead><tr><th>{t('sec.rules_tool')}</th><th>{t('sec.rules_risk')}</th>
              <For each={reglas().modes}>{(m) => <th>{t('sec.mode_' + m)}</th>}</For></tr></thead>
            <tbody><For each={reglas().rows}>{(r) => (
              <tr><td><code>{r.tool}</code></td><td>{t('sec.risk_' + r.risk)}</td>
                <For each={reglas().modes}>{(m) => <td><span class={`sec-pill ${r[m] === 'allow' ? 'on' : r[m] === 'deny' ? 'off' : 'warn'}`}>{t('sec.dec_' + r[m])}</span></td>}</For></tr>
            )}</For></tbody>
          </table></div>
        </Show>

        <PolicyRules />

        <h4 class="section-title sec-h">{t('sec.approvals_title')}</h4>
        <Show when={aprob().length} fallback={<StateEmpty inline title={t('sec.approvals_none')} />}>
          <div class="sheet-card"><table class="pv-table">
            <thead><tr><th>{t('pv.time')}</th><th>{t('sec.rules_tool')}</th><th>{t('pv.status')}</th></tr></thead>
            <tbody><For each={aprob()}>{(a) => (
              <tr><td>{hora(a.ts)}</td><td><code>{a.tool || '—'}</code></td>
                <td><span class={`sec-pill ${a.decision === 'allow' ? 'on' : 'off'}`}>{a.type === 'policy_denied' ? t('sec.dec_deny') : t('sec.dec_' + (a.decision || 'ask'))}</span></td></tr>
            )}</For></tbody>
          </table></div>
        </Show>

        <Show when={d().ignored?.length}>
          <details class="sec-ignored"><summary>{t('sec.ignored')} ({d().ignored.length})</summary><div class="disclosure-grid"><div>
            <ul><For each={d().ignored}>{(x) => <li>{x}</li>}</For></ul>
          </div></div></details>
        </Show>
        </SettingsFold>
        <section>
        <h4 class="section-title sec-h">{t('sec.trust_title')}</h4>
        <div class="sheet-card">
          <Show when={trust().length} fallback={<StateEmpty inline title={t('sec.trust_none')} />}>
            <For each={trust()}>{(f) => (
              <div class="sec-row sec-set">
                <div class="sec-set-text"><b class="sec-path">{f.label}</b></div>
                <button disabled={!!saving()} class="sp-undo sec-danger" onClick={() => setRevocar(f)}>{t('sec.trust_revoke')}</button>
              </div>
            )}</For>
          </Show>
          <Show when={revocar()}>
            <div class="sec-confirm" role="alertdialog" aria-label={t('sec.trust_revoke')}>
              <span>{t('sec.trust_confirm')} <b class="sec-path">{revocar().label}</b></span>
              <div class="sheet-actions">
                <button disabled={!!saving()} class="btn btn-glass" onClick={() => setRevocar(null)}>{t('ap.d12_dismiss')}</button>
                <button disabled={!!saving()} class="btn btn-primary sec-danger" onClick={quitarConfianza}>{t('sec.trust_revoke')}</button>
              </div>
            </div>
          </Show>
        </div>
        </section>
      </Show>
    </div>
  )
}
