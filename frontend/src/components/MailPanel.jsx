/** MailPanel.jsx — NEW-16/37/68: correo IMAP+SMTP. Buzón propio del agente (recomendado) o cuenta personal en solo lectura.
 * Triaje local con aviso de posible inyección; borradores; el envío SIEMPRE pasa por la tarjeta de compromiso (de, para, asunto y
 * cuerpo completos + huella): cualquier edición la invalida. Sin resultado conocido no se reenvía: se comprueba en enviados. */
import { For, Show, createSignal, onMount } from 'solid-js'
import { t } from '../stores/i18n.js'
import CommitmentCard from './CommitmentCard.jsx'

const H = { 'Content-Type': 'application/json' }
const api = (u, m = 'GET', b) => fetch('/api/mail' + u, { method: m, headers: H, body: b ? JSON.stringify(b) : undefined }).then(r => r.json()).catch(() => ({ error_key: 'err.network' }))

export default function MailPanel() {
  const [data, setData] = createSignal({ accounts: [], drafts: [] })
  const [msgs, setMsgs] = createSignal({})
  const [form, setForm] = createSignal({ identity: 'agent', imap_port: 993, smtp_port: 465 })
  const [card, setCard] = createSignal(null)
  const [err, setErr] = createSignal('')
  const load = async () => setData(await api(''))
  const run = async (p) => { const r = await p; setErr(r?.error_key || ''); await load(); return r }
  onMount(load)
  const f = (k) => (e) => setForm({ ...form(), [k]: e.currentTarget.value })
  const fetchAcc = async (id) => { const r = await run(api(`/accounts/${id}/fetch`, 'POST')); if (r.messages) setMsgs({ ...msgs(), [id]: r.messages }) }
  const prepare = async (d) => { const r = await run(api(`/drafts/${d.id}/prepare`, 'POST')); setCard(r.card || null) }
  const edit = async (d, k, v) => { setCard(null); await run(api(`/drafts/${d.id}`, 'PUT', { [k]: v })) }
  return (
    <div class="mail-panel">
      <p class="sheet-note">{t('mail.identity_note')}</p>
      <Show when={err()}><div class="term-note term-err" role="alert">{t(err())}</div></Show>
      <form class="mail-form" onSubmit={async (e) => { e.preventDefault(); await run(api('/accounts', 'POST', form())) }}>
        <select value={form().identity} onChange={f('identity')} aria-label={t('mail.agent')}>
          <option value="agent">{t('mail.agent')}</option><option value="personal">{t('mail.personal')}</option>
        </select>
        <input placeholder={t('mail.address')} aria-label={t('mail.address')} onInput={f('address')} />
        <input placeholder={t('mail.imap')} aria-label={t('mail.imap')} onInput={f('imap_host')} />
        <input placeholder={t('mail.smtp')} aria-label={t('mail.smtp')} onInput={f('smtp_host')} />
        <input type="password" autocomplete="off" placeholder={t('mail.password')} aria-label={t('mail.password')} onInput={f('password')} />
        <button class="btn btn-glass" type="submit">{t('mail.connect')}</button>
      </form>
      <For each={data().accounts}>{(a) => (
        <section class="mail-acc" data-identity={a.identity}>
          <div class="mail-acc-head"><b>{a.address}</b> <span>{t(a.identity === 'agent' ? 'mail.agent' : 'mail.personal')}</span>
            <Show when={!a.revoked} fallback={<span>{t('mail.revoked')}</span>}>
              <button class="btn btn-glass" onClick={() => fetchAcc(a.id)}>{t('mail.fetch')}</button>
              <label><input type="checkbox" checked={a.send_enabled} onChange={(e) => run(api(`/accounts/${a.id}`, 'PUT', { send_enabled: e.currentTarget.checked }))} />{t('mail.send_toggle')}</label>
              <button class="btn btn-glass" onClick={() => run(api(`/accounts/${a.id}/revoke`, 'POST'))}>{t('mail.revoke')}</button>
            </Show>
            <button class="btn btn-glass" onClick={() => run(api(`/accounts/${a.id}`, 'DELETE'))}>{t('mail.remove')}</button>
          </div>
          <ul class="mail-list">
            <For each={msgs()[a.id] || []}>{(m) => (
              <li data-urgency={m.triage?.urgency}>
                <Show when={m.triage?.urgency === 'high'}><b>{t('mail.urgent')} </b></Show>
                <span>{m.from} — {m.subject}</span> <small>{m.triage?.kind}</small>
                <Show when={m.triage?.suspicious}><span class="term-err"> {t('mail.suspicious')}</span></Show>
                <button class="btn btn-glass" onClick={() => run(api('/drafts', 'POST', { account: a.id, reply_to_uid: m.uid }))}>{t('mail.reply')}</button>
              </li>
            )}</For>
          </ul>
        </section>
      )}</For>
      <For each={data().drafts}>{(d) => (
        <section class="mail-draft" data-state={d.state}>
          <label>{t('mail.to')}<input value={d.to.join(', ')} disabled={d.state !== 'draft' && d.state !== 'failed'} onChange={(e) => edit(d, 'to', e.currentTarget.value)} /></label>
          <label>{t('mail.subject')}<input value={d.subject} disabled={d.state !== 'draft' && d.state !== 'failed'} onChange={(e) => edit(d, 'subject', e.currentTarget.value)} /></label>
          <label>{t('mail.body')}<textarea value={d.body} disabled={d.state !== 'draft' && d.state !== 'failed'} onChange={(e) => edit(d, 'body', e.currentTarget.value)} /></label>
          <small>{d.state}{d.error ? ' · ' + t(d.error) : ''}</small>
          <Show when={d.state === 'draft' || d.state === 'failed'}><button class="btn btn-glass" onClick={() => prepare(d)}>{t('mail.prepare')}</button></Show>
          <Show when={d.state === 'unknown'}>
            <button class="btn btn-glass" onClick={() => run(api(`/drafts/${d.id}/reconcile`, 'POST'))}>{t('mail.reconcile')}</button>
            <button class="btn btn-glass" onClick={() => run(api(`/drafts/${d.id}/reopen`, 'POST'))}>{t('mail.reopen')}</button>
          </Show>
          <Show when={card()?.draft === d.id}>
            <CommitmentCard c={card()} />
            <button class="btn btn-glass" onClick={async () => { await run(api(`/drafts/${d.id}/send`, 'POST', { fingerprint: card().fingerprint })); setCard(null) }}>{t('mail.send')}</button>
          </Show>
          <button class="btn btn-glass" onClick={() => run(api(`/drafts/${d.id}`, 'DELETE'))}>{t('mail.remove')}</button>
        </section>
      )}</For>
    </div>
  )
}
