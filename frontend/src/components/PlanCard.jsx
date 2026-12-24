/** PlanCard.jsx — CODE-04: aprobar, editar o rechazar el plan propuesto en modo plan antes de ejecutar nada.
 * La aprobación la registra el servidor con la huella del texto exacto; editar el plan exige aprobarlo de nuevo. */
import { createSignal, Show, For } from 'solid-js'
import { t } from '../stores/i18n.js'
import { patchMessageMeta, setPlanRun, activeConvId } from '../stores/chat.js'
import { cardState, parseSteps } from '../services/plancard.js'

export default function PlanCard(props) {
  const card = () => props.message.metadata?.plan_card
  const [edit, setEdit] = createSignal(false)
  const [draft, setDraft] = createSignal('')
  const [text, setText] = createSignal(card()?.edited_text || card()?.text || '')
  const [err, setErr] = createSignal('')
  const state = () => cardState(card(), text())
  const conv = () => activeConvId() || 'agent'

  async function decide(decision) {
    setErr('')
    const r = await fetch('/api/agent/plan/decision', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ conv_id: conv(), decision, proposed: card().text, plan: text(), incognito: !!props.incognito }) })
    const d = await r.json().catch(() => ({}))
    if (!r.ok) { setErr(d.detail || `HTTP ${r.status}`); return }
    patchMessageMeta(props.message.id, { plan_card: { ...card(), edited_text: text(), decision: { status: d.status, fp: d.fp, edited: d.edited } } })
    if (decision === 'approve') setPlanRun({ plan: text(), fp: d.fp })
  }
  const startEdit = () => { setDraft(text()); setEdit(true) }
  const saveEdit = () => { setText(draft()); setEdit(false) }

  return (
    <Show when={card()}>
      <section class="plan-card" data-state={state()} aria-label={t('plan.card_title')}>
        <header><strong>{t('plan.card_title')}</strong>
          <span class="plan-state" role="status" data-testid="plan-state">{t('plan.state_' + state())}</span></header>
        <Show when={!edit()} fallback={
          <div class="plan-edit">
            <textarea data-testid="plan-draft" aria-label={t('plan.edit_label')} rows="8" value={draft()} onInput={(e) => setDraft(e.currentTarget.value)} />
            <div class="plan-actions">
              <button class="btn btn-primary btn-xs" data-testid="plan-save" disabled={!draft().trim()} onClick={saveEdit}>{t('plan.save')}</button>
              <button class="btn btn-glass btn-xs" onClick={() => setEdit(false)}>{t('common.cancel')}</button>
            </div>
          </div>}>
          <Show when={parseSteps(text()).length} fallback={<p class="plan-prose">{text()}</p>}>
            <ol class="plan-steps"><For each={parseSteps(text())}>{(s) => <li>{s}</li>}</For></ol>
          </Show>
          <Show when={state() === 'proposed' || state() === 'edited'}>
            <div class="plan-actions">
              <button class="btn btn-primary btn-xs" data-testid="plan-approve" onClick={() => decide('approve')}>{state() === 'edited' ? t('plan.approve_edited') : t('plan.approve')}</button>
              <button class="btn btn-glass btn-xs" data-testid="plan-edit" onClick={startEdit}>{t('plan.edit')}</button>
              <button class="btn btn-glass btn-xs" data-testid="plan-reject" onClick={() => decide('reject')}>{t('plan.reject')}</button>
            </div>
          </Show>
        </Show>
        <Show when={state() === 'edited'}><p class="plan-hint">{t('plan.edited_hint')}</p></Show>
        <Show when={err()}><p class="plan-hint" role="alert">{err()}</p></Show>
      </section>
    </Show>
  )
}
