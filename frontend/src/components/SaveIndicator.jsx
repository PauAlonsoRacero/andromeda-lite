/**
 * SaveIndicator.jsx — VIS-06: indicador común de guardado. Se anuncia a lectores de pantalla (role=status, aria-live) y,
 * en conflicto, ofrece Sobrescribir / Descartar / Comparar. El estado lo lleva quien edita con services/savestate.js.
 */
import { Show, For } from 'solid-js'
import { t } from '../stores/i18n'
import { lineDiff } from '../services/savestate.js'

export default function SaveIndicator(props) {
  const st = () => props.state || 'saved'
  return (
    <div class="save-ind" data-save={st()}>
      <span class="save-ind-text" role="status" aria-live="polite">
        <span class="save-dot" aria-hidden="true" />{t('save.' + st())}
      </span>
      <Show when={st() === 'conflict'}>
        <div class="save-conflict" role="alertdialog" aria-label={t('save.conflict_title')}>
          <p>{t('save.conflict_desc')}</p>
          <div class="sheet-actions">
            <button class="btn btn-glass" onClick={props.onCompare}>{t('save.compare')}</button>
            <button class="btn btn-glass" onClick={props.onDiscard}>{t('save.discard')}</button>
            <button class="btn btn-primary" onClick={props.onOverwrite}>{t('save.overwrite')}</button>
          </div>
          <Show when={props.compare}>
            <ul class="save-diff" aria-label={t('save.compare')}>
              <For each={lineDiff(props.compare.server, props.compare.mine)}>{(d) => (
                <li class={`save-d save-d-${d.op === '=' ? 'eq' : d.op === '-' ? 'del' : 'add'}`}>
                  <span aria-hidden="true">{d.op === '=' ? ' ' : d.op === '-' ? '−' : '+'}</span>
                  <span class="sr-only">{d.op === '-' ? t('save.d_server') : d.op === '+' ? t('save.d_mine') : ''}</span>{d.text}
                </li>
              )}</For>
            </ul>
          </Show>
        </div>
      </Show>
    </div>
  )
}
