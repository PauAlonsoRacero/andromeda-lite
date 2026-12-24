/** CutNotice.jsx — la respuesta quedó a medias: por un error (P58) o por el límite de generación. Se avisa aunque ya hubiera texto. */
import { Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import Icon from './Icon'

export default function CutNotice(props) {
  return (
    <>
      <Show when={props.meta?.partial_error}>
        <div class="msg-partial-error" role="alert"><Icon name="warning" /> {t('act.partial_error')}: {props.meta.partial_error}</div>
      </Show>
      <Show when={props.meta?.usage?.truncated && !props.meta?.escalated}>
        <div class="msg-partial-error" role="status" data-testid="cut-notice"><Icon name="warning" /> {t(props.meta.usage.truncated === 'loop' ? 'act.cut_loop' : 'act.cut_length')}</div>
      </Show>
    </>
  )
}
