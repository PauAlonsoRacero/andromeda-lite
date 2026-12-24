/**
 * CodeHeaderTools.jsx — El único control de paneles en la barra superior de Andromeda Code: despliega y pliega el panel derecho.
 * Un punto avisa de que hay algo dentro que mirar (cambios por revisar, un hilo que te necesita) sin abrirlo.
 */
import { Show } from 'solid-js'
import { paneOpen, paneNews, toggleCodeDock } from '../stores/codePane.js'
import { threadsAttention } from '../stores/codeThreads.js'
import { t } from '../stores/i18n.js'

export default function CodeHeaderTools() {
  const news = () => !paneOpen() && (paneNews() || threadsAttention() > 0)
  return (
    <button class="ui-icon-btn code-dock-toggle" aria-expanded={paneOpen()} title={t('ux.code.panels')} aria-label={t('ux.code.panels')}
      data-testid="code-dock-toggle" onClick={toggleCodeDock}>
      <svg width="17" height="17" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.4" aria-hidden="true">
        <rect x="2.5" y="3.5" width="15" height="13" rx="3" /><path class="fill" d="M12.5 3.5v13" />
      </svg>
      <Show when={news()}><i class="code-dock-dot" data-testid="code-dock-news" /></Show>
    </button>
  )
}
