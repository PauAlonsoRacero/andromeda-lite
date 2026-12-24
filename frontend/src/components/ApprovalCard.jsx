/** ApprovalCard.jsx — CODE-05: qué se va a hacer, dónde y con qué argumentos EXACTOS (sin recortar), con huella y cuatro salidas:
 * permitir una vez · permitir en esta sesión · denegar · denegar y explicar (el motivo vuelve al modelo). */
import { createSignal, Show, For } from 'solid-js'
import { t } from '../stores/i18n.js'
import { tp } from '../services/pmnText.js'
import { approveStep } from '../stores/agent.js'
import { approvalWipe } from '../services/approvalWipe.js'
import { agentName } from './AgentTeam.jsx'
import { cardRows, riskKey, shortFp, canSession } from '../services/approvalcard.js'

export default function ApprovalCard(props) {
  const decide = (choice, note) => (props.onDecide ? props.onDecide(a(), choice, note) : approveStep(a().id, choice, note, props.convId))
  const a = () => props.approval
  const card = () => a().card
  const plan = () => a().name === 'plan'                    // visto bueno a un cambio grande (harness/plan_gate.py)
  const left = () => a().name === 'command_leftovers'       // lo que dejó un comando (harness/command_review.py)
  const title = () => (plan() ? tp('pmn.gate_title') : left() ? tp('pmn.left_title') : t('ag.approve_title'))
  const [explain, setExplain] = createSignal(false)
  const [note, setNote] = createSignal('')
  const busy = () => a().state === 'sending' || a().state === 'expired'      // AME-003: sin dobles clics; caducada = solo lectura hasta que el sondeo la retire
  return (
    <div class="apc-host"><div ref={(el) => approvalWipe(el, a().id)} class="ag-approve apc" role="alertdialog" aria-label={title()} data-testid="approval-card" data-kind={card()?.kind || 'other'} data-state={a().state || 'pending'} aria-busy={a().state === 'sending'}>
      <div class="ag-approve-t">
        <Show when={card()} fallback={<b>{title()}</b>}><b class="apc-risk" data-risk={card().risk}>{t(riskKey(card().risk))}</b></Show> <Show when={!plan() && !left()}><code>{a().name}</code></Show><Show when={a().agent}><small class="apc-agent" data-testid="approval-agent">{agentName(a().agent)}</small></Show></div>
      <Show when={a().reason}><p class="apc-reason">{a().reason}</p></Show>
      <Show when={card()} fallback={<pre class="ag-detail">{a().preview || JSON.stringify(a().args, null, 2)}</pre>}>
        <dl class="apc-rows">
          <For each={cardRows(card())}>{(r) => (
            <div class="apc-row" classList={{ warn: r.warn }} data-row={r.id}>
              <dt>{r.label ? t(r.label) : r.key}</dt>
              <dd><pre>{r.tv ? t(r.value) : r.value}</pre><Show when={r.warn && !r.id.startsWith('c:')}><span class="apc-warn">{t('ag.card_outside')}</span></Show></dd>
            </div>
          )}</For>
        </dl>
        <Show when={card().diff}><details open><summary>{t('ag.card_diff')}</summary><div class="disclosure-grid"><div><pre class="ag-detail apc-diff" data-testid="approval-diff">{card().diff}</pre></div></div></details></Show>
        <p class="apc-fp" title={card().fingerprint}>{t('ag.card_fp')}: <code>{shortFp(card().fingerprint)}</code></p>
      </Show>
      <Show when={a().error}><p class="apc-fp" role="alert" data-testid="approval-error">{a().error}</p></Show>
      <Show when={props.live}>
        <Show when={explain()} fallback={
          <div class="sheet-actions apc-actions">
            <button class="btn btn-glass" data-testid="approval-deny" disabled={busy()} onClick={() => decide('deny')}>{left() ? tp('pmn.left_undo') : t('ag.deny')}</button>
            <Show when={!left()}><button class="btn btn-glass" data-testid="approval-explain" disabled={busy()} onClick={() => setExplain(true)}>{t('ag.deny_explain')}</button></Show>
            <Show when={canSession(card())}>
              <button class="btn btn-glass" data-testid="approval-session" disabled={busy()} onClick={() => decide('session')}>{t('ag.allow_session')}</button>
            </Show>
            <button class="btn btn-primary" data-testid="approval-once" disabled={busy()} onClick={() => decide('once')}>{plan() ? tp('pmn.gate_ok') : left() ? tp('pmn.left_keep') : t('ag.allow_once')}</button>
          </div>}>
          <div class="apc-explain">
            <textarea data-testid="approval-note" rows="2" maxlength="300" aria-label={t('ag.deny_note')} placeholder={t('ag.deny_note')} value={note()} onInput={(e) => setNote(e.currentTarget.value)} />
            <div class="sheet-actions">
              <button class="btn btn-glass" onClick={() => setExplain(false)}>{t('common.cancel')}</button>
              <button class="btn btn-primary" data-testid="approval-deny-send" disabled={busy()} onClick={() => decide('deny', note())}>{t('ag.deny_send')}</button>
            </div>
          </div>
        </Show>
      </Show>
    </div></div>
  )
}
