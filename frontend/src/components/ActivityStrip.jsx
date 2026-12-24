// P60: tira de actividad — indeterminada salvo unidades verificadas; espera de permiso, error y cancelación explícitos.
import { Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { strip, announce } from '../services/activity.js'

export default function ActivityStrip(props) {
  const k = () => strip(props.state)
  return (
    <div class="activity-strip" role="status" aria-live="polite" aria-atomic="true" data-kind={k().kind}>
      <span class="sr-only">{announce(props.state)}</span>
      <Show when={k().kind === 'fraction'}>
        <progress max={k().total} value={k().done} aria-label={k().label} /> <span>{k().label} · {k().done}/{k().total}</span>
      </Show>
      <Show when={k().kind === 'indeterminate'}>
        <progress aria-label={t('act.working')} /> <span>{k().label || t('act.working')}</span>
      </Show>
      <Show when={k().kind === 'waiting'}><span>⏸ {t('act.waiting')}: {k().action}</span></Show>
      <Show when={k().kind === 'error'}>
        <span>⚠ {t('act.error')}: {k().message || k().code}</span>
        <Show when={props.onRetry}><button class="btn btn-glass" onClick={() => props.onRetry()}>{t('act.retry')}</button></Show>
      </Show>
      <Show when={k().kind === 'cancelled'}><span>{t('act.cancelled')}</span></Show>
      <Show when={k().kind !== 'done' && k().kind !== 'error' && k().kind !== 'cancelled' && props.onCancel}>
        <button class="btn btn-glass" onClick={() => props.onCancel()}>{t('act.cancel')}</button>
      </Show>
    </div>
  )
}
