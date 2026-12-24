/**
 * SubagentBudget.jsx — HAR-A07: cuánto del presupuesto de subagentes de la tarea en curso se ha gastado (llamadas y tokens,
 * agregados entre todos los hijos). Solo aparece cuando algún subagente ha terminado. Avisa al pasar del 80 %.
 */
import { Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { resumen, kTok } from '../services/subbudget.js'

function Barra(p) {
  return (
    <div class={`subbudget-row is-${p.b.level}`}>
      <span class="subbudget-label">{p.label}</span>
      <span class="subbudget-bar" role="progressbar" aria-label={p.label} aria-valuemin="0" aria-valuemax={p.b.max} aria-valuenow={p.b.used}>
        <span class="subbudget-fill" style={{ width: `${p.b.pct}%` }} />
      </span>
      <span class="subbudget-num">{p.fmt(p.b.used)} / {p.fmt(p.b.max)}</span>
    </div>
  )
}

export default function SubagentBudget(props) {
  const r = () => resumen(props.budget)
  return (
    <Show when={r()}>
      <section class="subbudget" aria-label={t('subagent.budget_title')}>
        <h4 class="section-title">{t('subagent.budget_title')}</h4>
        <Show when={r().calls} fallback={<p class="subbudget-plain">{t('subagent.budget_calls')}: {r().callsUsed}</p>}>
          <Barra b={r().calls} label={t('subagent.budget_calls')} fmt={String} />
        </Show>
        <Show when={r().tokens} fallback={<p class="subbudget-plain">{t('subagent.budget_tokens')}: {kTok(r().tokensUsed)}</p>}>
          <Barra b={r().tokens} label={t('subagent.budget_tokens')} fmt={kTok} />
        </Show>
        <Show when={r().calls?.level === 'full' || r().tokens?.level === 'full'}><p class="subbudget-warn" role="status">{t('subagent.budget_spent')}</p></Show>
      </section>
    </Show>
  )
}
