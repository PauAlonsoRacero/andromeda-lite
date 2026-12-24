/** GuideLink.jsx — Botón «?» que abre la guía en la tarea de ese punto de entrada (UI-06). */
import { t } from '../stores/i18n.js'
import { abrirGuia } from '../stores/guidefocus.js'

export default function GuideLink(props) {
  return (
    <button type="button" class="mac-iconbtn guide-link" data-guide={props.task} title={t('guide2.open_task')} aria-label={t('guide2.open_task')} onClick={() => abrirGuia(props.task)}>
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3"/><path d="M12 17h.01"/></svg>
    </button>
  )
}
