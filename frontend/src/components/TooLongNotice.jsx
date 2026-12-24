import { Show } from 'solid-js'
import { t } from '../stores/i18n.js'
import { emit } from '../stores/events.js'
import Icon from './Icon'

const DATO = { n: 'tokens', max: 'max_tokens', parts: 'parts', chars: 'max_chars' }

/** El texto no cabe en la ventana del modelo: cuánto ocupa, en cuántas partes hay que partirlo y un botón para editarlo. */
export default function TooLongNotice(props) {
  const body = () => t('err.long_body').replace(/\{(n|max|parts|chars)\}/g, (_, k) => Number(props.meta?.too_long?.[DATO[k]] || 0).toLocaleString())
  return (
    <Show when={props.meta?.error_kind === 'too_long'}>
      <div class="messagebubble-div-border-11" role="alert">
        <div class="messagebubble-div-display-12"><Icon name="warning" size={16} />{t('err.long_title')}</div>
        <div class="messagebubble-div-font-size-13">{body()}</div>
        <Show when={props.editable}>
          <div class="messagebubble-div-display-14">
            <button type="button" class="btn btn-glass btn-sm" onClick={() => emit('chat:edit-last')}>{t('err.long_cta')}</button>
          </div>
        </Show>
      </div>
    </Show>
  )
}
